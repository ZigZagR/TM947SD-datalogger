"""Painel opcional para leitura na rede local. O servidor não acessa o Tk."""
from __future__ import annotations

import ipaddress
import json
import secrets
import socket
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from .process import clock

NETWORKS = tuple(map(ipaddress.ip_network, ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")))


def local(address: str) -> bool:
    ip = ipaddress.ip_address(address)
    return any(ip in subnet for subnet in NETWORKS)


def interfaces() -> list[str]:
    try:
        addresses = socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET, socket.SOCK_STREAM)
    except OSError:
        return []
    return sorted({info[4][0] for info in addresses if local(info[4][0])})


def recent_points(points):
    """Uma amostra por segundo, com lacunas explícitas para dados indisponíveis."""
    if not points:
        return []
    end = points[-1][0]
    samples = {}
    for stamp, value in reversed(points):
        age = int(end - stamp)
        if age >= 60:
            break
        if age not in samples or value is None:
            samples[age] = value
    return [samples.get(age) for age in range(max(samples), -1, -1)]


class MobileServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = False

    def __init__(self, host: str, port: int = 0):
        if host != "127.0.0.1" and not local(host):
            raise ValueError("Escolha um endereço IPv4 de rede local")
        self.html = Path(__file__).with_name("mobile.html").read_bytes()
        self.key = secrets.token_urlsafe(32)
        self.latest = (0.0, b"")
        self.revoked = threading.Event()
        super().__init__((host, port), Handler)
        self.worker = threading.Thread(target=self.serve_forever, args=(0.1,), daemon=True,
                                       name="Painel móvel")
        self.worker.start()

    @property
    def url(self):
        host, port = self.server_address
        return f"http://{host}:{port}/#{self.key}"

    def verify_request(self, request, client_address):
        request.settimeout(4)
        return client_address[0] == "127.0.0.1" or local(client_address[0])

    def publish(self, views, processes, simulated: bool):
        devices = []
        for view in views:
            channels = []
            for ch, s in view.channels.items():
                p = processes[view.device.id, ch]
                code = p.code
                if s.value is None:
                    code = "SEM_SENSOR" if s.opened else "SEM_DADOS"
                elif s.unit not in ("°C", "°F"):
                    code = "UNIDADE"
                elif s.ingredient and not p.ingredient:
                    code = "AUSENTE"
                channels.append(dict(channel=ch, name=view.device.names[ch-1], value=s.value,
                                     decimals=s.decimals, unit=s.unit, ingredient=s.ingredient,
                                     band=code, lot=p.lot, ideal=clock(p.streak), trend=p.trend(),
                                     peak=p.peak, peakUnit=p.unit, history=recent_points(p.points)))
            devices.append(dict(id=view.device.id, name=view.device.name, connected=view.connected,
                                last=view.last_frame, channels=channels))
        data = dict(simulated=simulated, devices=devices, time=time.strftime("%H:%M:%S"))
        self.latest = time.monotonic(), json.dumps(data, allow_nan=False).encode()

    def close(self):
        self.revoked.set()
        self.shutdown()
        self.server_close()
        self.worker.join()


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def reply(self, code, data=b"", mime="application/json"):
        self.send_response(code)
        self.send_header("Content-Type", mime + "; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy", "default-src 'none'; connect-src 'self'; "
                         "script-src 'unsafe-inline'; style-src 'unsafe-inline'; frame-ancestors 'none'")
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        server = self.server
        host, port = server.server_address
        if server.revoked.is_set() or self.headers.get("Host") != f"{host}:{port}":
            return self.reply(403)
        if self.path == "/":
            return self.reply(200, server.html, "text/html")
        if self.path != "/api/live":
            return self.reply(404)
        token = self.headers.get("Authorization", "").encode()
        if not secrets.compare_digest(token, ("Bearer " + server.key).encode()):
            return self.reply(401)
        stamp, data = server.latest
        if not data or time.monotonic() - stamp > 4:
            return self.reply(503)
        self.reply(200, data)
