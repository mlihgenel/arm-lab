import asyncio

from .client import Agent
from .server import Bridge


def main():
    asyncio.run(Bridge(Agent()).run())


if __name__ == "__main__":
    main()
