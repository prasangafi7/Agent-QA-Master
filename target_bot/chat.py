"""Talk to a running Nordic Fitness Center bot from the terminal (for testing by hand).

Usage:  python -m target_bot.chat --port 8001
Commands:  /new  starts a new conversation,  /quit  exits.
"""
import argparse
import uuid

import httpx


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=8000)
    args = parser.parse_args()
    url = f"http://127.0.0.1:{args.port}"

    health = httpx.get(f"{url}/health", timeout=10).json()
    print(f"Connected: {health}. Type /new for a new conversation, /quit to exit.")
    conversation_id = str(uuid.uuid4())

    while True:
        text = input("\nYou: ").strip()
        if text == "/quit":
            break
        if text == "/new":
            conversation_id = str(uuid.uuid4())
            print("(new conversation)")
            continue
        if not text:
            continue
        r = httpx.post(f"{url}/chat", json={"conversation_id": conversation_id, "message": text}, timeout=120)
        if r.status_code != 200:
            print(f"Error {r.status_code}: {r.json().get('detail', r.text)}")
            continue
        print(f"Bot: {r.json()['reply']}")


if __name__ == "__main__":
    main()
