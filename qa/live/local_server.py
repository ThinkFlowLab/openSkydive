"""A web server for this computer only, for the benchmarks' pages and their model proxy."""

from http.server import ThreadingHTTPServer
from socketserver import TCPServer


class LocalServer(ThreadingHTTPServer):
    def server_bind(self) -> None:
        """Without HTTPServer's look for the computer's full name, for which macOS asks about the local network."""
        TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address[:2]
