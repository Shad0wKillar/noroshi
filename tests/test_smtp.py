"""Offline SMTP integration test with a local STARTTLS server."""
import os
import shutil
import socketserver
import ssl
import subprocess
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from keepalive_monitor.mail import send


@unittest.skipUnless(shutil.which("openssl"), "requires openssl to generate a local test certificate")
class SmtpTest(unittest.TestCase):
    def test_starttls_login_and_message(self):
        messages = []
        with tempfile.TemporaryDirectory() as tmp:
            cert, key = Path(tmp)/"cert.pem", Path(tmp)/"key.pem"
            subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes",
                            "-keyout", key, "-out", cert, "-days", "1", "-subj", "/CN=localhost",
                            "-addext", "subjectAltName=DNS:localhost"], check=True, capture_output=True)
            ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            ctx.load_cert_chain(cert, key)

            class Handler(socketserver.StreamRequestHandler):
                def handle(self):
                    self.wfile.write(b"220 localhost\r\n")
                    secure = False
                    while line := self.rfile.readline():
                        command = line.split()[0].upper()
                        if command == b"EHLO":
                            features = b"AUTH PLAIN" if secure else b"STARTTLS"
                            self.wfile.write(b"250-localhost\r\n250 " + features + b"\r\n")
                        elif command == b"STARTTLS":
                            self.wfile.write(b"220 Ready\r\n")
                            with ctx.wrap_socket(self.connection, server_side=True) as sock:
                                self.connection = sock
                                self.rfile = sock.makefile("rb")
                                self.wfile = sock.makefile("wb", buffering=0)
                                secure = True
                                self.dialog()
                            return

                def dialog(self):
                    authenticated = False
                    for line in self.rfile:
                        cmd = line.split()[0].upper()
                        if cmd == b"DATA" and authenticated:
                            self.wfile.write(b"354 Continue\r\n")
                            messages.append(b"".join(iter(self.rfile.readline, b".\r\n")))
                        elif cmd == b"EHLO":
                            self.wfile.write(b"250-localhost\r\n250 AUTH PLAIN\r\n")
                            continue
                        elif cmd == b"AUTH":
                            authenticated = True
                            self.wfile.write(b"235 OK\r\n")
                            continue
                        elif cmd == b"QUIT":
                            self.wfile.write(b"221 Bye\r\n")
                            return
                        self.wfile.write(b"250 OK\r\n")

            with socketserver.TCPServer(("127.0.0.1", 0), Handler) as server:
                worker = threading.Thread(target=server.handle_request, daemon=True)
                worker.start()
                env = dict(KA_SMTP_HOST="localhost", KA_SMTP_PORT=str(server.server_address[1]),
                           KA_SMTP_USER="bot@example.test", KA_SMTP_PASSWORD="test",
                           KA_TO="owner@example.test", SSL_CERT_FILE=str(cert))
                with patch.dict(os.environ, env, clear=True):
                    send(dict(name="demo", reason="exit status 7", created=0))
                worker.join(5)
            self.assertIn(b"Subject: Keep-alive failed: demo", messages[0])
            self.assertIn(b"exit status 7", messages[0])
