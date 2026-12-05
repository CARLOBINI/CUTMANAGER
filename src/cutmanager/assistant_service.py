from __future__ import annotations

import json

from PySide6.QtCore import QObject, QUrl, Signal
from PySide6.QtNetwork import QNetworkAccessManager, QNetworkRequest

from .i18n import LOCALES, tr

SERVICE = json.loads((LOCALES / "devstudio.json").read_text(encoding="utf-8"))["service"]
CLIENT = "CutManager/0.1"


def service_url(report=False):
    url = QUrl(SERVICE)
    if report:
        url.setPath(url.path().rsplit("/", 1)[0] + "/segnalazioni.php")
    return url


def allowed_url(url):
    return (url.scheme() == "https" and url.host() in ("devstudio.it", "www.devstudio.it")
            and url.port(443) == 443 and not url.userInfo()
            and url.path() in ("/chatphp/assistente.php", "/chatphp/segnalazioni.php"))


class AssistantService(QObject):
    def __init__(self, parent):
        super().__init__(parent)
        self.network = QNetworkAccessManager(self)

    def request(self, mode, code, payload, callback):
        url = service_url(mode == "report")
        if not allowed_url(url) or not code or any(ord(c) < 33 or ord(c) > 126 for c in code):
            callback(None, tr("Licenza DevStudio non disponibile."))
            return None
        request = QNetworkRequest(url)
        request.setAttribute(QNetworkRequest.Attribute.RedirectPolicyAttribute,
                             QNetworkRequest.RedirectPolicy.ManualRedirectPolicy)
        request.setHeader(QNetworkRequest.KnownHeaders.ContentTypeHeader, "application/json")
        request.setRawHeader(b"X-Assistente-Codice", code.encode("ascii"))
        request.setRawHeader(b"X-Assistente-Client", CLIENT.encode("ascii"))
        request.setTransferTimeout(190000 if mode == "chat" else 30000)
        body = {**payload, "codice": code} if mode == "chat" else payload
        reply = self.network.post(request, json.dumps(body, ensure_ascii=False).encode("utf-8"))

        def complete():
            try:
                status = reply.attribute(QNetworkRequest.Attribute.HttpStatusCodeAttribute) or 0
                try:
                    data = json.loads(bytes(reply.read(1_000_001)))
                except (ValueError, UnicodeError):
                    data = {}
                if not isinstance(data, dict):
                    data = {}
                if 200 <= status < 300 and data and not data.get("errore"):
                    callback(data, "")
                else:
                    detail = str(data.get("errore", ""))[:400].replace(code, "[…]")
                    callback(None, (detail or tr("Servizio DevStudio non disponibile (%1).", status)))
            finally:
                reply.deleteLater()

        reply.finished.connect(complete)
        return reply


class Conversation(QObject):
    text = Signal(str)
    error = Signal(str)
    busy = Signal(bool)

    def __init__(self, service, tool_runner, tools, parent):
        super().__init__(parent)
        self.service, self.run_tool, self.tools = service, tool_runner, tools
        self.history = []
        self.pending = None
        self.serial = 0

    def send(self, code, prompt, question):
        if self.pending is not None:
            return
        self.serial += 1
        self.busy.emit(True)
        messages = [{"role": "user", "content": question}]
        self._round(self.serial, code, prompt, messages, [], 0)

    def _round(self, serial, code, prompt, turn, texts, round_no):
        history = [message for unit in self.history for message in unit]
        payload = {"messages": [{"role": "system", "content": prompt}, *history, *turn], "tools": self.tools}

        def complete(response, error):
            if serial != self.serial:
                return
            self.pending = None
            if error:
                self.busy.emit(False)
                self.error.emit(error)
                return
            message = response.get("message")
            if not isinstance(message, dict):
                self.busy.emit(False)
                self.error.emit(tr("Risposta del servizio non valida."))
                return
            if message.get("refusal"):
                self.busy.emit(False)
                self.error.emit(str(message["refusal"])[:2000])
                return
            content = message.get("content")
            if isinstance(content, str) and content:
                texts.append(content)
            calls = message.get("tool_calls") or []
            if not calls:
                turn.append({"role": "assistant", "content": content or ""})
                self.history.append(turn)
                while len(self.history) > 12 or (len(self.history) > 1 and len(json.dumps(self.history)) > 120000):
                    self.history.pop(0)
                self.busy.emit(False)
                self.text.emit("\n\n".join(texts) or tr("Risposta del servizio non valida."))
                return
            if round_no >= 6 or not isinstance(calls, list) or len(calls) > 8:
                self.busy.emit(False)
                self.error.emit(tr("Limite delle verifiche raggiunto."))
                return
            clean, results = [], []
            for item in calls:
                if not isinstance(item, dict):
                    continue
                function = item.get("function")
                ident = item.get("id")
                if not isinstance(function, dict) or not isinstance(ident, str) or not ident:
                    continue
                call = {"name": function.get("name"), "arguments": function.get("arguments")}
                if not all(isinstance(value, str) for value in call.values()):
                    continue
                try:
                    args = json.loads(call["arguments"])
                    result = self.run_tool(call["name"], args if isinstance(args, dict) else {})
                except (ValueError, TypeError, KeyError):
                    result = {"error": "Invalid tool parameters"}
                clean.append({"type": "function", "id": ident, "function": call})
                results.append({"role": "tool", "tool_call_id": ident,
                                "content": json.dumps(result, ensure_ascii=False)})
            if not clean:
                self.busy.emit(False)
                self.error.emit(tr("Risposta del servizio non valida."))
                return
            turn.append({"role": "assistant", "content": content, "tool_calls": clean})
            turn.extend(results)
            self._round(serial, code, prompt, turn, texts, round_no + 1)

        self.pending = self.service.request("chat", code, payload, complete)

    def cancel(self):
        self.serial += 1
        if self.pending is not None:
            reply, self.pending = self.pending, None
            reply.abort()
        self.busy.emit(False)
