import unittest

from PySide6.QtCore import QUrl

from cutmanager.assistant import redact, requests_xla_demo
from cutmanager.assistant_service import Conversation, allowed_url, service_url


class MockService:
    def __init__(self):
        self.requests = []

    def request(self, mode, code, payload, callback):
        self.requests.append((mode, code, payload, callback))
        return object()


class AssistantTests(unittest.TestCase):
    def test_explicit_visual_xla_requests_open_the_local_demo(self):
        for question in ("Mostrami la dimostrazione visiva di impaginazione Fotoba XLA.",
                         "Fammi vedere il montaggio Fotoba", "Show me the XLA layout",
                         "Zeige mir die Fotoba-Anordnung", "Mostra a montagem Fotoba",
                         "请展示 Fotoba XLA 排版", "Fotoba XLAのデモを見せて"):
            self.assertTrue(requests_xla_demo(question), question)
        for question in ("A cosa serve il barcode XLA?", "Mostrami il codice XLA",
                         "Mostra una foto", "How is blade spacing calculated?"):
            self.assertFalse(requests_xla_demo(question), question)

    def test_device_code_goes_only_to_the_devstudio_origin(self):
        self.assertTrue(allowed_url(service_url()))
        self.assertTrue(allowed_url(service_url(report=True)))
        for url in ("http://devstudio.it/chatphp/assistente.php",
                    "https://devstudio.it.other.example/chatphp/assistente.php",
                    "https://devstudio.it@other.example/chatphp/assistente.php",
                    "https://devstudio.it:8443/chatphp/assistente.php"):
            self.assertFalse(allowed_url(QUrl(url)))

    def test_tour_tool_round_preserves_server_contract(self):
        service = MockService()
        tools = [{"type": "function", "function": {"name": "start_tour"}}]
        calls, answers = [], []

        def run(name, args):
            calls.append((name, args))
            return {"ok": True}

        client = Conversation(service, run, tools, None)
        client.text.connect(answers.append)
        client.send("TEST-SERVICE", "Answer in English", "Show the Fotoba tour")
        mode, code, request, complete = service.requests[0]
        self.assertEqual((mode, code), ("chat", "TEST-SERVICE"))
        self.assertNotIn(code, str(request))
        self.assertEqual(request["tools"], tools)
        complete({"message": {"content": None, "tool_calls": [
            {"id": "call_1", "function": {"name": "start_tour", "arguments": '{"id":"xla"}'}}]}}, "")
        self.assertEqual(calls, [("start_tour", {"id": "xla"})])
        request, complete = service.requests[1][2:]
        self.assertEqual(request["messages"][-1]["tool_call_id"], "call_1")
        complete({"message": {"content": "The tour is open."}}, "")
        self.assertEqual(answers, ["The tour is open."])

    def test_redact_codes_file_names_and_addresses(self):
        sample = "Open customer.pdf\nEmail name@example.com\nCode 1234987\nC:\\Users\\A\\private.png"
        masked = redact(sample, "1234987")
        for sensitive in ("customer.pdf", "name@example.com", "1234987", "Users"):
            self.assertNotIn(sensitive, masked)
