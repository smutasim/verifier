"""The local web server behind vkit.ui.static and vkit.fixtures.fake_server."""
import socketserver
from http.server import ThreadingHTTPServer


class LocalServer(ThreadingHTTPServer):
    def server_bind(self):
        socketserver.TCPServer.server_bind(self)      # skips HTTPServer's getfqdn(), which takes many seconds on some Macs
        self.server_name, self.server_port = self.server_address[:2]
