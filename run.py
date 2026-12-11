import argparse
import json
import os
import socket
import sys
import threading
import webbrowser
from pathlib import Path

from app.config import DEFAULT_ADMIN_KEY, Settings
from app.store import Requests


def main():
    if not sys.stdout.isatty():
        sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="Бот фонда РЭЙ")
    parser.add_argument("--host", default="127.0.0.1", help="адрес для подключений, по умолчанию только локальный")
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--open", action="store_true", help="открыть чат в браузере")
    parser.add_argument("--applications", action="store_true", help="показать готовые заявки в JSON")
    parser.add_argument("--db", type=Path, default=None)
    args = parser.parse_args()
    settings = Settings.from_env()
    if args.db:
        settings.db_path = args.db
    if args.applications:
        print(json.dumps(list(Requests(settings.db_path).entries()), ensure_ascii=False, indent=2))
        return
    with socket.socket() as probe:
        if os.name != "nt":
            probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            probe.bind((args.host, args.port))
        except OSError as exc:
            parser.exit(1, f"Не удалось открыть порт {args.port}. Попробуйте python run.py --port {args.port + 1}.\n{exc}\n")
    import uvicorn
    from app.main import create_app

    if args.host not in {"127.0.0.1", "localhost", "::1"} and settings.admin_key == DEFAULT_ADMIN_KEY:
        print("Внимание: сервер доступен из сети, а ADMIN_KEY не задан. Журнал и заявки защищены ключом по умолчанию.", flush=True)
    url = f"http://127.0.0.1:{args.port}/"
    print(f"Чат фонда РЭЙ — {url}\nДля остановки нажмите Ctrl+C.", flush=True)
    if args.open:
        threading.Timer(1.0, webbrowser.open, [url]).start()
    uvicorn.run(create_app(settings), host=args.host, port=args.port, log_level="warning")


if __name__ == "__main__":
    main()
