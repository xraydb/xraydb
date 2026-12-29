"""So many questions in so many seconds from the same place. Only in memory."""

import collections, socket, threading, time


class Limit:
    """most at once, and as many again over the given seconds. 0: no limit."""

    def __init__(self, most, seconds):
        self.most, self.seconds, self.lock, self.asked = (
            most,
            seconds,
            threading.Lock(),
            collections.OrderedDict(),
        )

    def ok(self, who, cost=1):
        """cost 0 only asks whether there is one left."""
        if not self.most:
            return True
        now = time.time()
        with self.lock:
            left, last = self.asked.pop(who, (self.most, now))
            left = min(self.most, left + (now - last) * self.most / self.seconds)
            enough = left >= max(cost, 1)
            self.asked[who] = left - cost if enough else left, now
            while len(self.asked) > 20000:
                self.asked.popitem(last=False)
            return enough


class Patience:
    """Hangs up on whoever takes too long to send a question. The timeout of a connection only counts from byte to byte."""

    def __init__(self, seconds=20):
        self.seconds, self.waiting = seconds, {}
        threading.Thread(target=self.watch, daemon=True).start()

    def begin(self, connection):
        self.waiting[connection] = time.time()

    def done(self, connection):
        self.waiting.pop(connection, None)

    def watch(self):
        while True:
            time.sleep(1)
            for connection, since in list(self.waiting.items()):
                if since > time.time() - self.seconds:
                    continue
                self.done(connection)
                try:
                    connection.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
