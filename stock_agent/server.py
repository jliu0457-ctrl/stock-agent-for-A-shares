"""Loopback HTTP server for static UI and JSON API."""
import csv
import io
import json
import logging
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from .chat import ChatAgent, ModelError
from .config import LOCAL_DIR, ROOT, load_settings
from .market import MarketService
from .store import Store

LOGGER = logging.getLogger("stock_agent")
MAX_BODY = 2_000_000


def create_server(host="127.0.0.1", port=8765, settings=None, db_path=None):
    if host not in ("127.0.0.1", "localhost"):
        raise ValueError("初版仅允许绑定本机回环地址。")
    config = load_settings() if settings is None else dict(settings)
    market = MarketService(config)
    store = Store(db_path or LOCAL_DIR / "data" / "assistant.sqlite3")
    agent = ChatAgent(market, store, config)

    class Handler(BaseHTTPRequestHandler):
        server_version = "StockAssistant/0.1"

        def setup(self):
            super().setup()
            self.connection.settimeout(20)

        def _discard_body(self):
            if self.command != "POST":
                return
            try:
                size = int(self.headers.get("Content-Length", "0"))
                if 0 < size <= MAX_BODY:
                    self.rfile.read(size)
            except (ValueError, OSError):
                pass

        def log_message(self, fmt, *args):
            # Only log status, never question text, provider response or secrets.
            LOGGER.info("%s %s", self.command, args[1] if len(args) > 1 else "")

        def _allowed(self):
            allowed_hosts = {f"127.0.0.1:{self.server.server_port}", f"localhost:{self.server.server_port}"}
            host_header = self.headers.get("Host", "").lower()
            if host_header not in allowed_hosts:
                self._discard_body()
                self._json({"error": "仅允许通过本机地址访问。"}, 403)
                return False
            origin = self.headers.get("Origin")
            if origin and origin not in {"http://" + h for h in allowed_hosts}:
                self._discard_body()
                self._json({"error": "不允许跨站请求。"}, 403)
                return False
            return True

        def _send(self, body, content_type, status=200, headers=None):
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Content-Security-Policy", "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'")
            for key, value in (headers or {}).items():
                self.send_header(key, value)
            self.end_headers()
            self.wfile.write(body)

        def _json(self, data, status=200):
            self._send(json.dumps(data, ensure_ascii=False, allow_nan=False).encode("utf-8"), "application/json; charset=utf-8", status)

        def _body(self):
            size = int(self.headers.get("Content-Length", "0"))
            if size <= 0 or size > MAX_BODY:
                raise ValueError("请求内容为空或超过 2MB。")
            raw = self.rfile.read(size)
            if self.headers.get("Content-Type", "").split(";")[0].strip() != "application/json":
                raise ValueError("请求内容必须为 JSON。")
            data = json.loads(raw.decode("utf-8"))
            if not isinstance(data, dict):
                raise ValueError("JSON 内容必须为对象。")
            return data

        def do_GET(self):
            if not self._allowed():
                return
            try:
                url = urlsplit(self.path)
                params = parse_qs(url.query)
                if url.path == "/api/config":
                    return self._json({"default_provider": config.get("MARKET_PROVIDER", "demo"),
                        "providers": market.providers_info(),
                        "llm": {"configured": bool(config.get("DEEPSEEK_API_KEY")),
                                "model": config.get("DEEPSEEK_MODEL", "deepseek-flash"),
                                "mode": "deepseek" if config.get("DEEPSEEK_API_KEY") else "rules"},
                        "capabilities": {"daily": True, "minute": False, "csv_import": True}, "version": "0.1.0"})
                if url.path == "/api/analyze":
                    result = market.analyze(params.get("symbol", ["600519"])[0],
                        lookback=int(params.get("lookback", ["20"])[0]),
                        provider=params.get("provider", [config.get("MARKET_PROVIDER", "demo")])[0],
                        as_of=params.get("as_of", [None])[0])
                    return self._json(store.save_snapshot(result))
                if url.path == "/api/export":
                    analysis = store.snapshot(params.get("snapshot_id", [""])[0])
                    stream = io.StringIO(newline="")
                    fields = ["date", "open", "high", "low", "close", "volume", "amount"]
                    writer = csv.DictWriter(stream, fieldnames=fields, extrasaction="ignore")
                    writer.writeheader()
                    writer.writerows(analysis["bars"])
                    filename = f"{analysis['stock']['code']}_{'DEMO_' if analysis['meta'].get('is_demo') else ''}{analysis['meta']['as_of']}.csv"
                    return self._send(stream.getvalue().encode("utf-8-sig"), "text/csv; charset=utf-8", headers={"Content-Disposition": f'attachment; filename="{filename}"'})
                assets = {"/": ("index.html", "text/html"), "/index.html": ("index.html", "text/html"),
                          "/app.js": ("app.js", "text/javascript"), "/style.css": ("style.css", "text/css")}
                if url.path in assets:
                    filename, mime = assets[url.path]
                    return self._send((ROOT / "web" / filename).read_bytes(), mime + "; charset=utf-8")
                self._json({"error": "页面或接口不存在。"}, 404)
            except (ValueError, TypeError, UnicodeError) as exc:
                self._json({"error": str(exc)}, 400)
            except (ConnectionError, TimeoutError):
                self._json({"error": "行情请求超时，请重试；未切换为演示数据。"}, 502)
            except Exception:
                LOGGER.error("GET failed: %s", urlsplit(self.path).path)
                self._json({"error": "服务处理失败，请查看本地配置或重启。"}, 500)

        def do_POST(self):
            if not self._allowed():
                return
            try:
                body = self._body()
                path = urlsplit(self.path).path
                if path == "/api/chat":
                    return self._json(agent.chat(body.get("message"), body.get("snapshot_id"), body.get("session_id")))
                if path == "/api/import":
                    content, symbol, name = body.get("content"), body.get("symbol"), body.get("name", "")
                    if not isinstance(content, str) or not isinstance(symbol, str) or not isinstance(name, str):
                        raise ValueError("请提供 CSV 文本、股票代码和名称。")
                    market.import_csv(content, symbol, name,
                        volume_unit=body.get("volume_unit", "股"), amount_unit=body.get("amount_unit", "元"),
                        adjustment=body.get("adjustment", "未声明"))
                    result = market.analyze(symbol, provider="csv", lookback=20)
                    return self._json(store.save_snapshot(result))
                self._json({"error": "接口不存在。"}, 404)
            except ModelError as exc:
                self._json({"error": str(exc)}, 502)
            except (ValueError, TypeError, UnicodeError) as exc:
                self._json({"error": str(exc)}, 400)
            except Exception:
                LOGGER.error("POST failed: %s", urlsplit(self.path).path)
                self._json({"error": "服务处理失败，请检查配置后重试。"}, 500)

        def do_OPTIONS(self):
            self._json({"error": "不支持跨站访问。"}, 403)

    server = ThreadingHTTPServer((host, int(port)), Handler)
    server.daemon_threads = True
    server.market, server.store, server.agent = market, store, agent
    return server
