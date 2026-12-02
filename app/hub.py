import asyncio, json, queue


class Hub:
    """Thread-safe fan-out of live events to WebSocket clients (the in-process stand-in for the Kafka -> dashboard path)."""

    def __init__(self):
        self.clients = set(); self.q = queue.Queue(maxsize=20000)

    def publish(self, kind, data):
        try: self.q.put_nowait((kind, data))
        except queue.Full: pass

    async def pump(self):
        while True:
            await asyncio.sleep(0.2)
            if not self.clients:
                try:
                    while True: self.q.get_nowait()
                except queue.Empty: pass
                continue
            batch = []
            try:
                while len(batch) < 400: batch.append(self.q.get_nowait())
            except queue.Empty: pass
            if not batch: continue
            msg = json.dumps([dict(k=k, d=d) for k, d in batch], default=str)
            dead = []
            for ws in list(self.clients):
                try: await ws.send_text(msg)
                except Exception: dead.append(ws)
            for ws in dead: self.clients.discard(ws)
