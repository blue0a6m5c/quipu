"""Mastodonの通知を受信し、独立したワーカーでOllamaと通信する。"""
from collections import deque
from queue import Full, Queue
from threading import Lock, Thread
import time

import requests
from mastodon import StreamListener, MastodonUnauthorizedError

from config import config
from logger import logger
from mastodon_client import new_client, reply_to_status
from ollama_client import ask
from text_utils import clean_post_text

RETRY = (5, 10, 30, 60)
MAX_WAIT = 300


class Replies:
    def __init__(self):
        self.jobs = Queue(maxsize=8)
        self.pending = set()
        self.recent = deque(maxlen=1024)
        self.last = {}
        self.lock = Lock()

    def submit(self, status, prompt):
        now = time.monotonic()
        user = status.account.id
        with self.lock:
            self.last = {k: t for k, t in self.last.items()
                         if now - t < config["rate_limit"]["interval"]}
            if user in self.pending or user in self.last or status.id in self.recent:
                logger.info("Duplicate or rate-limited mention skipped")
                return
            try:
                self.jobs.put_nowait((now, status, prompt))
            except Full:
                logger.warning("Reply queue full, mention skipped")
                return
            self.pending.add(user)
        logger.info("Mention queued")

    def process_one(self):
        queued, status, prompt = self.jobs.get()
        user = status.account.id
        sent = False
        try:
            start = time.monotonic()
            if start - queued > MAX_WAIT:
                logger.warning("Expired mention skipped")
                return
            try:
                reply = ask(prompt)
                logger.info("Ollama replied in %.2f sec", time.monotonic() - start)
            except requests.exceptions.Timeout:
                logger.warning("Ollama timeout after %.2f sec", time.monotonic() - start)
                reply = "zzz..."
            except requests.exceptions.ConnectionError:
                logger.warning("Ollama unavailable")
                reply = "……まだ寝ています。"
            except Exception as exc:
                logger.error("Ollama response failed (%s)", type(exc).__name__)
                return

            reply_to_status(status, reply)
            sent = True
            logger.info("Reply sent")
        except Exception as exc:
            logger.error("Reply failed (%s)", type(exc).__name__)
        finally:
            with self.lock:
                self.pending.discard(user)
                if sent:
                    self.last[user] = time.monotonic()
                    self.recent.append(status.id)
            self.jobs.task_done()

    def run(self):
        while True:
            self.process_one()


class QuipuListener(StreamListener):
    def __init__(self, my_account_id, replies):
        super().__init__()
        self.my_account_id = my_account_id
        self.replies = replies
        self.connected_at = None

    def handle_stream(self, response):
        self.connected_at = time.monotonic()
        logger.info("Streaming connected")
        super().handle_stream(response)

    def on_notification(self, notification):
        try:
            if notification.type != "mention" or not notification.status:
                return
            status = notification.status
            account = status.account
            if account.id == self.my_account_id or getattr(account, "bot", False):
                return
            server = account.acct.rpartition("@")
            if server[1] and server[2] not in config["mastodon"]["allowed_servers"]:
                return
            prompt = clean_post_text(status.content)
            if prompt:
                self.replies.submit(status, prompt)
        except Exception as exc:
            logger.warning("Notification skipped (%s)", type(exc).__name__)


def listen(replies):
    step = 0
    while True:
        listener = None
        try:
            # ストリームと返信でHTTPセッションを共有しない。
            client = new_client()
            me = client.account_verify_credentials()
            listener = QuipuListener(me.id, replies)
            client.stream_user(listener, timeout=90)
            logger.warning("Stream closed")
        except MastodonUnauthorizedError:
            logger.error("Mastodon authentication rejected. Check config.yaml")
            time.sleep(300)
            continue
        except Exception as exc:
            logger.warning("Stream unavailable (%s)", type(exc).__name__)

        if (listener is not None and listener.connected_at is not None
                and time.monotonic() - listener.connected_at >= 60):
            step = 0
        delay = RETRY[step]
        logger.info("Reconnecting in %d seconds", delay)
        time.sleep(delay)
        step = min(step + 1, len(RETRY) - 1)


def main():
    replies = Replies()
    Thread(target=replies.run, name="quipu-replies", daemon=True).start()
    logger.info("Quipu started. Ollama is called only for mentions.")
    listen(replies)


if __name__ == "__main__":
    main()
