"""Tests for core/background.py — how background work picks Celery or a thread."""
import base64
import json
from email.mime.image import MIMEImage
from unittest import mock

from django.core import mail
from django.core.mail import EmailMultiAlternatives
from django.test import SimpleTestCase, override_settings

from core import background

# A 1×1 transparent PNG — enough for an inline-logo attachment.
PNG = bytes.fromhex(
    "89504e470d0a1a0a0000000d4948445200000001000000010806000000"
    "1f15c4890000000d49444154789c6360000002000154a24f5d0000000049454e44ae426082"
)


class FakeTask:
    name = "tests.fake"

    def __init__(self):
        self.calls = []
        self.apply_async = mock.Mock()

    def __call__(self, *args):
        self.calls.append(args)


def _reset_worker_state():
    background._worker_state.update(ok=None, checked=0.0)


class WorkerAvailableTests(SimpleTestCase):
    def setUp(self):
        _reset_worker_state()
        self.addCleanup(_reset_worker_state)

    @override_settings(REDIS_URL="")
    def test_no_redis_url_means_no_worker_and_no_probe(self):
        with mock.patch.object(background, "_probe_worker") as probe:
            self.assertFalse(background.worker_available())
        probe.assert_not_called()

    @override_settings(REDIS_URL="redis://:x@127.0.0.1:6380")
    def test_verdict_is_remembered_between_calls(self):
        with mock.patch.object(background, "_probe_worker", return_value=True) as probe:
            self.assertTrue(background.worker_available())
            self.assertTrue(background.worker_available())
        self.assertEqual(probe.call_count, 1)

    @override_settings(REDIS_URL="redis://:x@127.0.0.1:6380")
    def test_forget_makes_the_next_call_ask_again(self):
        with mock.patch.object(background, "_probe_worker", side_effect=[True, False]) as probe:
            self.assertTrue(background.worker_available())
            background.forget_worker_state()
            self.assertFalse(background.worker_available())
        self.assertEqual(probe.call_count, 2)

    @override_settings(REDIS_URL="redis://:x@127.0.0.1:1", CELERY_BROKER_URL="redis://:x@127.0.0.1:1/0")
    def test_unreachable_redis_probes_false_quickly(self):
        # Port 1 refuses at once; the probe must say "no" rather than raise.
        self.assertFalse(background._probe_worker())


class DispatchTests(SimpleTestCase):
    def test_sync_runs_inline(self):
        task = FakeTask()
        self.assertEqual(background.dispatch(task, 7, "x", sync=True), "inline")
        self.assertEqual(task.calls, [(7, "x")])
        task.apply_async.assert_not_called()

    @override_settings(CELERY_TASK_ALWAYS_EAGER=True)
    def test_eager_setting_runs_inline(self):
        task = FakeTask()
        self.assertEqual(background.dispatch(task, 1), "inline")
        self.assertEqual(task.calls, [(1,)])

    def test_worker_up_queues_the_task(self):
        task = FakeTask()
        with mock.patch.object(background, "worker_available", return_value=True), \
                mock.patch.object(background, "run_in_thread") as thread:
            self.assertEqual(background.dispatch(task, 5, "u"), "celery")
        task.apply_async.assert_called_once_with(args=(5, "u"))
        thread.assert_not_called()

    def test_no_worker_runs_on_a_thread(self):
        task = FakeTask()
        with mock.patch.object(background, "worker_available", return_value=False), \
                mock.patch.object(background, "run_in_thread") as thread:
            self.assertEqual(background.dispatch(task, 5), "thread")
        task.apply_async.assert_not_called()
        thread.assert_called_once_with(task, 5, name="tests.fake")

    def test_queue_failure_falls_back_to_a_thread_and_rechecks(self):
        task = FakeTask()
        task.apply_async.side_effect = ConnectionError("broker went away")
        with mock.patch.object(background, "worker_available", return_value=True), \
                mock.patch.object(background, "forget_worker_state") as forget, \
                mock.patch.object(background, "run_in_thread") as thread:
            self.assertEqual(background.dispatch(task, 5), "thread")
        forget.assert_called_once()
        thread.assert_called_once()

    def test_thread_runner_logs_instead_of_losing_an_exception(self):
        def boom():
            raise ValueError("bad row")

        with self.assertLogs("core.background", level="ERROR") as logs:
            background.run_in_thread(boom, name="boom").join(timeout=5)
        self.assertIn("Background job boom failed", logs.output[0])


def _message():
    msg = EmailMultiAlternatives(
        subject="Bestätigung – PR 4500012345 ✓",
        body="Plain text body",
        from_email="noreply@example.com",
        to=["a@example.com"],
        cc=["c@example.com"],
        bcc=["hidden@example.com"],
    )
    msg.attach_alternative('<p>HTML <img src="cid:logo"></p>', "text/html")
    msg.mixed_subtype = "related"
    image = MIMEImage(PNG, _subtype="png")
    image.add_header("Content-ID", "<logo>")
    image.add_header("Content-Disposition", "inline", filename="logo.png")
    msg.attach(image)
    return msg


class EmailRoundTripTests(SimpleTestCase):
    def test_payload_is_plain_json(self):
        payload = background.serialize_email(_message())
        self.assertEqual(json.loads(json.dumps(payload)), payload)
        self.assertEqual(payload["recipients"],
                         ["a@example.com", "c@example.com", "hidden@example.com"])

    def test_delivered_copy_keeps_subject_parts_and_bcc_envelope(self):
        original = _message()
        background.deliver_serialized(background.serialize_email(original))

        self.assertEqual(len(mail.outbox), 1)
        sent = mail.outbox[0]
        self.assertEqual(sent.subject, original.subject)
        self.assertEqual(sent.recipients(),
                         ["a@example.com", "c@example.com", "hidden@example.com"])

        mime = sent.message()
        self.assertIsNone(mime["Bcc"])  # envelope only, never a header
        parts = {part.get_content_type(): part for part in mime.walk()}
        self.assertIn("text/plain", parts)
        self.assertIn("text/html", parts)
        self.assertEqual(parts["image/png"]["Content-ID"], "<logo>")
        self.assertEqual(parts["image/png"].get_payload(decode=True), PNG)

    def test_smtp_style_flatten_uses_crlf(self):
        payload = background.serialize_email(_message())
        sent = background.RawEmailMessage(
            base64.b64decode(payload["raw"]),
            from_email=payload["from_email"], recipients=payload["recipients"])
        wire = sent.message().as_bytes(linesep="\r\n")
        self.assertIn(b"\r\n", wire)
        self.assertNotIn(b"\r\r", wire)

    def test_worker_up_queues_the_email(self):
        from core.tasks import send_email_task

        with mock.patch.object(background, "worker_available", return_value=True), \
                mock.patch.object(send_email_task, "apply_async") as queue:
            self.assertEqual(background.send_email_async(_message()), "celery")
        payload = queue.call_args.kwargs["args"][0]
        self.assertEqual(payload["recipients"][-1], "hidden@example.com")

    def test_oversized_email_goes_to_a_thread(self):
        from core.tasks import send_email_task

        with mock.patch.object(background, "worker_available", return_value=True), \
                mock.patch.object(background, "MAX_QUEUED_EMAIL_BYTES", 10), \
                mock.patch.object(send_email_task, "apply_async") as queue, \
                mock.patch.object(background, "run_in_thread") as thread:
            self.assertEqual(background.send_email_async(_message()), "thread")
        queue.assert_not_called()
        thread.assert_called_once()

    def test_no_worker_sends_on_a_thread(self):
        # run_in_thread replaced by a direct call so the locmem send is observable.
        with mock.patch.object(background, "worker_available", return_value=False), \
                mock.patch.object(background, "run_in_thread",
                                  side_effect=lambda fn, *a, name=None: fn(*a)):
            self.assertEqual(background.send_email_async(_message()), "thread")
        self.assertEqual(len(mail.outbox), 1)

    def test_thread_send_failure_reaches_the_callers_handler(self):
        failures = []
        broken = _message()
        broken.send = mock.Mock(side_effect=OSError("smtp down"))
        with mock.patch.object(background, "worker_available", return_value=False), \
                mock.patch.object(background, "run_in_thread",
                                  side_effect=lambda fn, *a, name=None: fn(*a)):
            background.send_email_async(broken, on_error=lambda m, exc: failures.append((m, exc)))
        self.assertEqual([(m, str(e)) for m, e in failures], [(broken, "smtp down")])

    def test_a_list_without_a_worker_goes_out_on_one_thread_in_order(self):
        messages = [_message(), _message(), _message()]
        messages[1].send = mock.Mock(side_effect=OSError("bad address"))
        sent, failed, threads = [], [], []

        def fake_thread(fn, *a, name=None):
            threads.append(name)
            fn(*a)

        with mock.patch.object(background, "worker_available", return_value=False), \
                mock.patch.object(background, "run_in_thread", side_effect=fake_thread):
            mode = background.send_emails_async(messages, on_sent=sent.append,
                                                on_error=lambda m, exc: failed.append(m))
        self.assertEqual(mode, "thread")
        self.assertEqual(threads, ["email"])           # one thread, not one per message
        self.assertEqual(sent, [messages[0], messages[2]])   # a failure does not stop the rest
        self.assertEqual(failed, [messages[1]])

    def test_a_queue_failure_part_way_sends_only_the_unqueued_rest(self):
        from core.tasks import send_email_task

        messages = [_message(), _message(), _message()]
        leftover = []
        with mock.patch.object(background, "worker_available", return_value=True), \
                mock.patch.object(background, "forget_worker_state"), \
                mock.patch.object(send_email_task, "apply_async",
                                  side_effect=[None, ConnectionError("gone")]) as queue, \
                mock.patch.object(background, "run_in_thread",
                                  side_effect=lambda fn, *a, name=None: leftover.append(fn)):
            self.assertEqual(background.send_emails_async(messages), "thread")
        self.assertEqual(queue.call_count, 2)     # stops trying after the first failure
        self.assertEqual(len(leftover), 1)
        leftover[0]()                             # the thread's work: messages 2 and 3 only
        self.assertEqual(len(mail.outbox), 2)
