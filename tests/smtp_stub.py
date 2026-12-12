"""A tiny stdlib SMTP receiver for tests (no TLS, no auth). Nothing leaves localhost."""

import socketserver
import threading


class StubSMTP:
    def __init__(self, reject_rcpt: bool = False):
        self.messages: list[dict] = []
        outer = self

        class H(socketserver.StreamRequestHandler):
            def reply(self, line):
                self.wfile.write((line + "\r\n").encode())

            def handle(self):
                self.reply("220 stub ESMTP")
                msg = {"from": "", "to": [], "data": ""}
                while True:
                    raw = self.rfile.readline()
                    if not raw:
                        return
                    cmd = raw.decode(errors="replace").strip()
                    up = cmd.upper()
                    if up.startswith("EHLO") or up.startswith("HELO"):
                        self.reply("250 stub")
                    elif up.startswith("MAIL FROM"):
                        msg["from"] = cmd.split(":", 1)[1].strip()
                        self.reply("250 ok")
                    elif up.startswith("RCPT TO"):
                        if outer.reject_rcpt:
                            self.reply("550 no such user")
                        else:
                            msg["to"].append(cmd.split(":", 1)[1].strip())
                            self.reply("250 ok")
                    elif up == "DATA":
                        self.reply("354 go")
                        lines = []
                        while True:
                            ln = self.rfile.readline().decode(errors="replace")
                            if ln in (".\r\n", ".\n", ""):
                                break
                            lines.append(ln)
                        msg["data"] = "".join(lines)
                        outer.messages.append(msg)
                        msg = {"from": "", "to": [], "data": ""}
                        self.reply("250 queued")
                    elif up == "QUIT":
                        self.reply("221 bye")
                        return
                    else:
                        self.reply("250 ok")

        self.reject_rcpt = reject_rcpt
        self.srv = socketserver.ThreadingTCPServer(("127.0.0.1", 0), H)
        self.srv.daemon_threads = True
        self.port = self.srv.server_address[1]
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def stop(self):
        self.srv.shutdown()
        self.srv.server_close()
