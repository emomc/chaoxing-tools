"""Install a fresh authenticated HTTPS gateway without exposing internal APIs."""

import argparse
import hashlib
import ipaddress
import json
import os
from pathlib import Path
import shutil
import ssl
import subprocess


def gateway_config(address, public_port):
    address = str(ipaddress.IPv4Address(address))
    if not 1 <= public_port <= 65535:
        raise ValueError("Invalid public port")
    authority = address if public_port == 443 else f"{address}:{public_port}"
    return f"""map $http_host $xingguang_host_ok {{
    default 0;
    "{authority}" 1;
}}
map $http_origin $xingguang_origin_ok {{
    default 0;
    "" 1;
    "https://{authority}" 1;
}}
map $http_origin $xingguang_upstream_origin {{
    "" "";
    default "http://127.0.0.1:3312";
}}
map $http_sec_fetch_site $xingguang_cross_site {{
    default 0;
    "cross-site" 1;
}}
limit_req_zone $binary_remote_addr zone=xingguang_requests:1m rate=30r/s;
limit_conn_zone $binary_remote_addr zone=xingguang_connections:1m;

server {{
    listen 443 ssl default_server;
    server_name {address};
    ssl_certificate /etc/xingguang-gateway/server.crt;
    ssl_certificate_key /etc/xingguang-gateway/server.key;
    ssl_protocols TLSv1.2 TLSv1.3;
    ssl_session_cache shared:XingguangTLS:2m;
    ssl_session_timeout 10m;
    server_tokens off;
    client_max_body_size 64k;
    client_body_timeout 15s;
    keepalive_timeout 30s;

    if ($xingguang_host_ok = 0) {{ return 421; }}
    if ($xingguang_origin_ok = 0) {{ return 403; }}
    if ($xingguang_cross_site = 1) {{ return 403; }}

    limit_req zone=xingguang_requests burst=60 nodelay;
    limit_req_status 429;
    limit_conn xingguang_connections 24;

    add_header X-Frame-Options DENY always;
    add_header X-Content-Type-Options nosniff always;
    add_header Referrer-Policy no-referrer always;
    add_header Cache-Control no-store always;
    add_header Content-Security-Policy "frame-ancestors 'none'; object-src 'none'; base-uri 'self'" always;

    location = /api/shutdown {{ return 403; }}
    location = /api/backend {{
        if ($request_method !~ ^(GET|HEAD)$) {{ return 403; }}
        include /etc/xingguang-gateway/proxy.conf;
    }}
    location / {{
        include /etc/xingguang-gateway/proxy.conf;
    }}
}}
"""


PROXY_CONFIG = """proxy_pass http://127.0.0.1:3312;
proxy_http_version 1.1;
proxy_set_header Host 127.0.0.1:3312;
proxy_set_header Origin $xingguang_upstream_origin;
proxy_set_header Authorization "";
proxy_set_header Connection "";
proxy_set_header X-Forwarded-For $remote_addr;
proxy_set_header X-Forwarded-Proto https;
proxy_connect_timeout 5s;
proxy_read_timeout 330s;
proxy_send_timeout 30s;
proxy_redirect off;
"""


def private_write(path, value, mode=0o600):
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, mode)
    with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as stream:
        stream.write(value)


def install(address, port):
    if os.geteuid() != 0:
        raise PermissionError("Root is required for the initial gateway installation")
    config = gateway_config(address, port)
    directory = Path("/etc/xingguang-gateway")
    site = Path("/etc/nginx/sites-available/xingguang")
    enabled = Path("/etc/nginx/sites-enabled/xingguang")
    for path in (directory, site, enabled):
        if path.exists() or path.is_symlink():
            raise FileExistsError(f"Refusing to overwrite {path}")
    if not shutil.which("nginx") or not shutil.which("openssl"):
        raise RuntimeError("Install nginx and openssl first")
    defaults = Path("/etc/nginx/sites-enabled")
    others = [path.name for path in defaults.iterdir() if path.name != "default"]
    if others:
        raise RuntimeError("Existing virtual hosts require manual review")
    directory.mkdir(mode=0o750)
    import grp
    group = grp.getgrnam("www-data").gr_gid
    os.chown(directory, 0, group)
    private_write(directory / "proxy.conf", PROXY_CONFIG, 0o644)
    subprocess.run([
        "openssl", "req", "-x509", "-newkey", "rsa:3072", "-sha256", "-nodes",
        "-keyout", str(directory / "server.key"), "-out", str(directory / "server.crt"),
        "-days", "180", "-subj", f"/CN={address}",
        "-addext", f"subjectAltName=IP:{address},IP:127.0.0.1",
        "-addext", "basicConstraints=critical,CA:FALSE",
        "-addext", "keyUsage=critical,digitalSignature,keyEncipherment",
        "-addext", "extendedKeyUsage=serverAuth",
    ], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    (directory / "server.key").chmod(0o600)
    (directory / "server.crt").chmod(0o644)
    private_write(site, config, 0o644)
    default = defaults / "default"
    if default.is_symlink() and default.resolve() == Path("/etc/nginx/sites-available/default"):
        default.unlink()
    elif default.exists():
        raise RuntimeError("Unexpected default virtual host; no service was started")
    enabled.symlink_to(site)
    subprocess.run(["nginx", "-t"], check=True)
    certificate = ssl.PEM_cert_to_DER_cert(
        (directory / "server.crt").read_text(encoding="ascii")
    )
    metadata = {
        "url": f"https://{address}" + (f":{port}" if port != 443 else "") + "/",
        "certificate_sha256": hashlib.sha256(certificate).hexdigest(),
        "certificate_type": "self-signed",
        "internal_web": "127.0.0.1:3312",
        "public_listen_port": 443,
    }
    private_write(directory / "deployment.json", json.dumps(metadata, indent=2) + "\n")
    print(json.dumps(metadata, indent=2))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--public-ip", required=True)
    parser.add_argument("--public-port", type=int, required=True)
    options = parser.parse_args()
    install(options.public_ip, options.public_port)


if __name__ == "__main__":
    main()
