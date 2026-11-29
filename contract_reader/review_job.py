"""Cancellation shared by the review worker and its local HTTP requests."""
import asyncio
import json
import threading
from concurrent.futures import CancelledError
from contextvars import ContextVar

import httpx


active_job = ContextVar("active_review", default=None)


class ReviewCancelled(Exception):
    pass


class ReviewJob:
    def __init__(self, loop):
        self.loop = loop
        self.lock = threading.Lock()
        self.cancelled = False
        self.saved = False
        self.pending = None

    def check(self):
        if self.cancelled:
            raise ReviewCancelled()

    def cancel(self):
        with self.lock:
            if self.saved:
                return False
            self.cancelled = True
            if self.pending is not None:
                self.pending.cancel()
            return True

    def request(self, endpoint, path, payload, deadline=None):
        async def post():
            async with httpx.AsyncClient(base_url=endpoint, timeout=600, trust_env=False) as client:
                if path != "/api/chat":
                    return await client.post(path, json=payload)
                async with client.stream("POST", path, json={**payload, "stream": True}) as response:
                    if response.is_error:
                        await response.aread()
                        return response
                    text = []
                    async for line in response.aiter_lines():
                        if not line.strip():
                            continue
                        event = json.loads(line)
                        if event.get("error"):
                            return httpx.Response(503, json={"error":event["error"]})
                        text.append(event.get("message", {}).get("content", ""))
                        if event.get("done"):
                            return httpx.Response(200, json={"message":{"content":"".join(text)}, "done":True})
                    raise httpx.ReadError("Local model stream ended before completion")

        async def request_with_deadline():
            async with asyncio.timeout(deadline):
                return await post()
        return self.run(request_with_deadline if deadline is not None else post)

    def run(self, operation):
        """Wait in a worker thread while the local HTTP operation runs on the app loop."""
        with self.lock:
            self.check()
            self.pending = asyncio.run_coroutine_threadsafe(operation(), self.loop)
            pending = self.pending
        try:
            return pending.result()
        except CancelledError as exc:
            raise ReviewCancelled() from exc
        finally:
            with self.lock:
                self.pending = None
