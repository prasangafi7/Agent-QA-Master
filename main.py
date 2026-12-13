"""Agent QA Master: start one full test run.

    python main.py                                      # test the buggy chatbot (TARGET_URL in .env)
    python main.py --target-url http://127.0.0.1:8000   # test the clean chatbot
    python main.py --rounds 1                           # one round, without the Judge -> Planner loop
    python main.py --help                               # all options

The same as `python -m qa_team.main`. Start the chatbot under test first (see README.md).
"""
import asyncio

from qa_team.main import main

if __name__ == "__main__":
    asyncio.run(main())
