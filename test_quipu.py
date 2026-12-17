import unittest
from threading import Thread, Event
from types import SimpleNamespace as Obj
from unittest.mock import patch, call

import requests
import quipu as q
import ollama_client as ollama
import mastodon_client as mastodon


def mention(n=1, user=2, acct="guest", bot=False, content="@quipu こんにちは"):
    return Obj(type="mention", status=Obj(id=n, visibility="private", content=content,
               account=Obj(id=user, acct=acct, bot=bot)))


class QuipuTests(unittest.TestCase):
    def setUp(self):
        self.r = q.Replies()
        self.listener = q.QuipuListener(1, self.r)
        for name in ('logger', 'ask', 'reply_to_status'):
            p = patch.object(q, name)
            setattr(self, name, p.start())
            self.addCleanup(p.stop)
        self.ask.return_value = "ok"

    def test_async(self):
        started, release = Event(), Event()
        def slow(prompt):
            started.set()
            release.wait(3)
            return "ok"
        self.ask.side_effect = slow
        self.listener.on_notification(mention())
        thread = Thread(target=self.r.process_one)
        thread.start()
        try:
            self.assertTrue(started.wait(1))
            self.listener.on_notification(mention(2, 3))
            self.listener.on_notification(mention(3, 2))
            self.assertEqual(self.r.jobs.qsize(), 1)
            self.reply_to_status.assert_not_called()
        finally:
            release.set()
            thread.join(4)
        self.r.process_one()
        self.assertEqual(self.reply_to_status.call_count, 2)

    def test_filters(self):
        for n in (mention(user=1), mention(bot=True), mention(acct='user@invalid.invalid'),
                  mention(content='@quipu'), Obj(type='follow'), Obj(type='mention',status=None)):
            self.listener.on_notification(n)
        self.assertTrue(self.r.jobs.empty())
        with patch.dict(q.config['mastodon'], allowed_servers={'allowed.test'}):
            self.listener.on_notification(mention(acct='user@allowed.test'))
        self.assertEqual(self.r.jobs.qsize(), 1)

    def test_duplicate_and_rate_limit(self):
        self.listener.on_notification(mention())
        self.r.process_one()
        self.listener.on_notification(mention(2))
        self.r.last.clear()
        self.listener.on_notification(mention())
        self.assertTrue(self.r.jobs.empty())

    def test_queue_bound_and_expiry(self):
        for i in range(10):
            self.listener.on_notification(mention(i, i+2))
        self.assertEqual(self.r.jobs.qsize(), 8)
        with patch.object(q.time,'monotonic',return_value=1e12):
            self.r.process_one()
        self.ask.assert_not_called()
        self.assertNotIn(2,self.r.pending)
        self.assertNotIn(11,self.r.pending)

    def test_offline_then_recovery(self):
        self.ask.side_effect = [requests.ConnectionError(), requests.ReadTimeout(), 'ok']
        for i in range(3):
            self.listener.on_notification(mention(i,i+2))
            self.r.process_one()
        self.assertEqual([c.args[1] for c in self.reply_to_status.call_args_list],
                         ['……まだ寝ています。', 'zzz...', 'ok'])

    def test_failure_isolation(self):
        self.ask.side_effect = [ValueError(), 'ok', 'ok']
        self.reply_to_status.side_effect = [RuntimeError(), None]
        for i in range(3):
            self.listener.on_notification(mention(i,i+2))
            self.r.process_one()
        self.assertFalse(self.r.pending)
        self.assertEqual(list(self.r.recent),[2])

    @patch('ollama_client.requests.post')
    def test_payload(self, post):
        post.return_value.json.return_value = {'message': {'content':'OK'}}
        self.assertEqual(ollama.ask('test'),'OK')
        args = post.call_args.kwargs
        self.assertIs(args['json']['think'],False)
        self.assertNotIn('keep_alive',args['json'])
        self.assertEqual(args['json']['messages'][0]['content'],ollama.personality)
        self.assertEqual(args['timeout'],(3,240))

    @patch.object(mastodon.mastodon,'status_post')
    def test_privacy(self, post):
        mastodon.reply_to_status(mention().status, 'ok')
        post.assert_called_once_with(status='ok',in_reply_to_id=1,visibility='private',
                                     idempotency_key='quipu-1')

    @patch('quipu.time.sleep',side_effect=[None,None,None,None,KeyboardInterrupt])
    @patch('quipu.new_client')
    def test_reconnect(self, factory, sleep):
        factory.return_value.stream_user.side_effect = [OSError(),None,TimeoutError(),None,None]
        with self.assertRaises(KeyboardInterrupt):
            q.listen(self.r)
        self.assertEqual(sleep.call_args_list, [call(t) for t in [5,10,30,60,60]])
        self.ask.assert_not_called()

    @patch('quipu.time.sleep',side_effect=KeyboardInterrupt)
    @patch('quipu.new_client')
    def test_authentication(self, factory, sleep):
        factory.return_value.account_verify_credentials.side_effect=q.MastodonUnauthorizedError('test')
        with self.assertRaises(KeyboardInterrupt):
            q.listen(self.r)
        sleep.assert_called_once_with(300)
