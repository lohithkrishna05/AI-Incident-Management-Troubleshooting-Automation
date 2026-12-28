"""A small app that fails and sends its log to n8n, to set off the whole workflow.

    docker compose stop demo-db              # break the database first
    python demo/failing_app.py database

    python demo/failing_app.py missing-key   # a bug, so nothing has to be broken
"""

import argparse
import io
import logging
import urllib.error
import urllib.request

import psycopg

N8N_URL = "http://localhost:5678/webhook/logs"
DATABASE_URL = "postgresql://demo:demo@127.0.0.1:5434/demo"

log = logging.getLogger("shop")


def save_order() -> None:
    with psycopg.connect(DATABASE_URL, connect_timeout=5) as db:
        db.execute("SELECT 1")


def show_order_total() -> None:
    order = {"id": 1042, "items": 3}
    print(order["total"])


ACTIONS = {"database": save_order, "missing-key": show_order_total}


def run(action: str) -> str:
    """Do the action and return everything the app logged."""
    text = io.StringIO()
    logging.basicConfig(
        stream=text, level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s"
    )
    log.info("Handling order 1042")
    try:
        ACTIONS[action]()
    except Exception:
        log.exception("Order 1042 failed")
    else:
        log.info("Order 1042 is done")
    return text.getvalue()


def send(text: str) -> str:
    request = urllib.request.Request(
        N8N_URL, data=text.encode(), headers={"Content-Type": "text/plain"}
    )
    with urllib.request.urlopen(request, timeout=90) as response:
        return response.read().decode()


def main() -> None:
    parser = argparse.ArgumentParser(description="Fail, and send the log to n8n.")
    parser.add_argument("action", choices=ACTIONS)
    text = run(parser.parse_args().action)
    print(text)
    if "ERROR" not in text:
        raise SystemExit("Nothing failed. Run this first: docker compose stop demo-db")
    try:
        print("n8n answered:", send(text))
    except urllib.error.HTTPError as error:
        raise SystemExit(f"n8n answered with an error: {error.code} {error.read().decode()}")
    except OSError as error:
        raise SystemExit(f"Could not reach n8n at {N8N_URL}: {error}")


if __name__ == "__main__":
    main()
