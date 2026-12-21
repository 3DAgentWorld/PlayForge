import asyncio
import contextlib


async def acquire_for_client(resource, request, poll_seconds=0.5):
    if await request.is_disconnected():
        return False
    waiter = asyncio.create_task(resource.acquire())
    transferred = False
    try:
        while True:
            done, _ = await asyncio.wait({waiter}, timeout=poll_seconds)
            if await request.is_disconnected():
                return False
            if done:
                await waiter
                transferred = True
                return True
    finally:
        if not waiter.done():
            waiter.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await waiter
        if not transferred and not waiter.cancelled() and waiter.exception() is None:
            resource.release()
