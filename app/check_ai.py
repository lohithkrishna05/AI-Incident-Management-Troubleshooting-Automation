"""Find out where a connection to Gemini gets stuck.

Run it from the project folder:  python -m app.check_ai
It never prints the API key.
"""

import os
import socket
import ssl
import sys
import time
import urllib.request

import httpx2
from dotenv import load_dotenv

from app.ai import AIError, Gemini, get_ai

HOST = "generativelanguage.googleapis.com"
PREFER_IPV4 = 'echo "precedence ::ffff:0:0/96  100" | sudo tee -a /etc/gai.conf'


def main() -> int:
    load_dotenv()
    try:
        ai = get_ai()
    except AIError as error:
        return problem(str(error))
    ok(f"The API key is set. Model: {ai.model}")

    if urllib.request.getproxies().get("https"):
        print("NOTE     A proxy is set, so the direct connection is not checked.")
    elif not network_works():
        return 1
    if not key_and_model_work(ai):
        return 1
    return 0 if question_works(ai) else 1


def network_works() -> bool:
    try:
        found = socket.getaddrinfo(HOST, 443, type=socket.SOCK_STREAM)
    except socket.gaierror as error:
        problem(f"The name {HOST} was not found ({error}). Check the internet connection.")
        return False
    ok("The address of Gemini was found.")

    ipv4 = [address[4] for address in found if address[0] == socket.AF_INET]
    ipv6 = [address[4] for address in found if address[0] == socket.AF_INET6]
    ipv4_works = bool(ipv4) and connects("IPv4", ipv4[0])
    ipv6_works = bool(ipv6) and connects("IPv6", ipv6[0])
    if ipv4_works and ipv6 and not ipv6_works:
        print("         IPv4 works but IPv6 does not. Programs that try IPv6 first can wait a")
        print("         long time. This makes Ubuntu try IPv4 first:")
        print(f"         {PREFER_IPV4}")
    return ipv4_works or ipv6_works


def connects(name: str, address: tuple) -> bool:
    start = time.monotonic()
    step = "connect"
    try:
        with socket.create_connection(address[:2], timeout=5) as connection:
            step = "set up encryption"
            with ssl.create_default_context().wrap_socket(connection, server_hostname=HOST):
                ok(f"Connected over {name} in {time.monotonic() - start:.1f} seconds.")
                return True
    except OSError as error:
        problem(f"Could not {step} over {name}: {error}")
        return False


def key_and_model_work(ai: Gemini) -> bool:
    try:
        response = httpx2.get(
            f"https://{HOST}/v1beta/models/{ai.model}",
            headers={"x-goog-api-key": os.environ["GEMINI_API_KEY"].strip()},
            timeout=20,
        )
    except httpx2.HTTPError as error:
        problem(f"Google did not reply: {type(error).__name__} {error}")
        return False
    if response.status_code == 200:
        ok("Google accepted the key, and the model exists.")
        return True
    try:
        reason = response.json()["error"]["message"]
    except (ValueError, KeyError, TypeError):
        reason = "no reason given"
    problem(f"Google replied with status {response.status_code}: {reason}")
    return False


def question_works(ai: Gemini) -> bool:
    print("...      Asking a one-word question. This can take up to 2 minutes.", flush=True)
    schema = {"type": "object", "properties": {"word": {"type": "string"}}, "required": ["word"]}
    quick = Gemini(os.environ["GEMINI_API_KEY"].strip(), ai.model, answer_seconds=60)
    start = time.monotonic()
    try:
        quick.ask("Answer in one word.", "What colour is the sky?", schema)
    except AIError as error:
        problem(f"After {time.monotonic() - start:.0f} seconds: {error}")
        return False
    ok(f"Gemini answered in {time.monotonic() - start:.0f} seconds. Everything works.")
    return True


def ok(text: str) -> None:
    print(f"OK       {text}", flush=True)


def problem(text: str) -> int:
    print(f"PROBLEM  {text}", flush=True)
    return 1


if __name__ == "__main__":
    sys.exit(main())
