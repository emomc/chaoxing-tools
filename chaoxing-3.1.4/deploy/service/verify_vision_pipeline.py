"""Check the deployed image pipeline with generated data, without touching course jobs."""

import base64
import io
import json
from pathlib import Path
import subprocess
import sys
import time
import urllib.request


def request(port, path, token):
    query = urllib.request.Request(
        f"http://127.0.0.1:{port}{path}", headers={"Authorization": "Bearer " + token},
    )
    with urllib.request.urlopen(query, timeout=15) as response:
        return json.load(response)


def main():
    if not Path("/opt/chaoxing/api/vision_pipeline.py").is_file():
        raise RuntimeError("Run this diagnostic only on the deployed Linux server")
    sys.path.insert(0, "/opt/chaoxing")
    from PIL import Image, ImageDraw, ImageFont
    from api.question_images import prepare_question_images
    from api.webai_client import WebAIClient, validated_completion

    backend_token = Path("/var/lib/chaoxing-backend/api-token").read_text().strip()
    ai_token = Path("/var/lib/webai-bridge/operator-token").read_text().strip()
    health = request(3100, "/v1/health", backend_token)
    if health.get("status") != "ok":
        raise RuntimeError("Learning backend is not ready")
    queue = request(3000, "/admin/queue", ai_token)
    if queue.get("total") != 0:
        raise RuntimeError("AI queue is busy; no diagnostic was sent")
    pid = subprocess.check_output(
        ["systemctl", "show", "chaoxing-backend", "--property=MainPID", "--value"], text=True,
    ).strip()
    environment = dict(
        item.decode().split("=", 1)
        for item in Path(f"/proc/{int(pid)}/environ").read_bytes().split(b"\0") if b"=" in item
    )
    vision_key_env = environment.get("CHAOXING_AI_VISION_KEY_ENV", "WEBAI_VISION_API_KEY")
    client = WebAIClient({
        "webai_endpoint": environment["CHAOXING_AI_ENDPOINT"],
        "webai_key_env": "UNUSED_SYNTHETIC_CHECK_KEY",
        "webai_key": environment["WEBAI_API_KEY"],
        "webai_model": health["ai_model"],
        "webai_model_fallbacks": health.get("ai_model_fallbacks", []),
        "webai_vision_endpoint": environment.get("CHAOXING_AI_VISION_ENDPOINT", ""),
        "webai_vision_model": health["ai_vision_model"],
        "webai_vision_model_fallbacks": health.get("ai_vision_model_fallbacks", []),
        "webai_vision_key": environment.get(vision_key_env, ""),
        "webai_timeout": "180", "webai_vision_pipeline_timeout": "540",
        "webai_stream": "true", "min_interval_seconds": "3",
    })
    images = []
    for index, text in enumerate((
        "y = ln(1/(2-x))", "x > 2", "x < 2", "x != 2", "all real x",
    ), 1):
        font = ImageFont.load_default(size=48)
        bounds = font.getbbox(text)
        image = Image.new("RGB", (max(520, bounds[2] - bounds[0] + 60), 140), "white")
        ImageDraw.Draw(image).text((30, 35), text, fill="black", font=font)
        output = io.BytesIO()
        image.save(output, format="PNG")
        images.append({
            "id": f"image_{index}",
            "source": "data:image/png;base64," + base64.b64encode(output.getvalue()).decode("ascii"),
        })
    question = prepare_question_images({
        "type": "single",
        "title": "Synthetic diagnostic only. Find the real domain of the function in [image_1]. "
            "Choose the matching option image.",
        "options": "A. [image_2]\nB. [image_3]\nC. [image_4]\nD. [image_5]",
        "has_images": True, "images": images,
    })
    started = time.monotonic()
    try:
        answers = validated_completion(
            client, question, attempts=1,
            on_stage=lambda stage: print(json.dumps({
                "synthetic_only": True, "stage": stage,
            }), flush=True),
        )
        verified = answers == ["B. [image_3]"]
        print(json.dumps({
            "synthetic_only": True, "images": len(images), "answers": answers,
            "verified": verified, "diagnostics": client.last_diagnostics,
            "seconds": round(time.monotonic() - started, 2),
            "course_jobs_modified": False, "question_bank_modified": False,
        }, ensure_ascii=False), flush=True)
        return 0 if verified else 1
    except Exception as exc:
        print(json.dumps({
            "synthetic_only": True, "verified": False, "error_type": type(exc).__name__,
            "diagnostics": client.last_diagnostics,
            "course_jobs_modified": False, "question_bank_modified": False,
        }, ensure_ascii=False), flush=True)
        return 1
    finally:
        client.close()


if __name__ == "__main__":
    raise SystemExit(main())
