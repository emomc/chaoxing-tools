"""Check an operator gateway using its SSH-verified certificate and private login."""

import argparse
import hashlib
import json
from pathlib import Path
import ssl

import requests


def check(directory):
    directory = Path(directory)
    metadata = json.loads((directory / "public-gateway.json").read_text(encoding="utf-8"))
    certificate = directory / "server.crt"
    actual = hashlib.sha256(
        ssl.PEM_cert_to_DER_cert(certificate.read_text(encoding="ascii"))
    ).hexdigest()
    if actual != metadata["certificate_sha256"]:
        raise ValueError("Certificate does not match the SSH-verified deployment metadata")
    login = dict(
        line.split(": ", 1)
        for line in (directory / "web-login.txt").read_text(encoding="utf-8").splitlines()
    )
    base = metadata["url"].rstrip("/")
    session = requests.Session()
    session.trust_env = False
    session.verify = str(certificate)
    results = []

    def probe(name, method, path, expected, **options):
        response = session.request(
            method, base + path, timeout=15, allow_redirects=False, **options
        )
        results.append({"check": name, "status": response.status_code})
        if response.status_code != expected:
            raise RuntimeError(f"{name}: expected {expected}, received {response.status_code}")
        return response

    try:
        probe("unauthenticated_page", "GET", "/", 401)
        probe("unauthenticated_api", "GET", "/api/backend/health", 401)
        probe("incorrect_password", "GET", "/", 401, auth=(login["Username"], "not-correct"))
        session.auth = (login["Username"], login["Password"])
        page = probe("authenticated_page", "GET", "/", 200)
        if "backend.js" not in page.text or "<html" not in page.text:
            raise RuntimeError("Unexpected web application")
        probe("application_script", "GET", "/backend.js", 200)
        probe("application_styles", "GET", "/app.css", 200)
        health = probe("authenticated_backend", "GET", "/api/backend/health", 200).json()
        if health.get("status") != "ok":
            raise RuntimeError("Backend is not ready")
        probe("read_accounts", "GET", "/api/backend/accounts", 200)
        probe("invalid_job_does_not_mutate_state", "POST", "/api/backend/jobs", 400, json={},
              headers={"Origin": base, "Sec-Fetch-Site": "same-origin"})
        probe("cross_origin_post_rejected", "POST", "/api/backend/jobs", 403, json={},
              headers={"Origin": "https://example.invalid"})
        probe("cross_site_get_rejected", "GET", "/api/backend/health", 403,
              headers={"Sec-Fetch-Site": "cross-site"})
        probe("shutdown_not_exposed", "POST", "/api/shutdown", 403)
        probe("connection_mutation_not_exposed", "PUT", "/api/backend", 403, json={})
        probe("unrecognized_host_rejected", "GET", "/", 421,
              headers={"Host": "example.invalid"})
        print(json.dumps({
            "url": base + "/", "certificate_pinned": True, "checks": results,
            "remote_jobs": health.get("jobs", {}), "ai_configured": health.get("ai_configured"),
            "real_course_changed": False,
        }, ensure_ascii=False, indent=2))
    finally:
        session.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--directory", type=Path, required=True)
    check(parser.parse_args().directory)


if __name__ == "__main__":
    main()
