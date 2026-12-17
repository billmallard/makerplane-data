# SPDX-License-Identifier: Apache-2.0
# Serve one file as /device/config on 127.0.0.1 (AER-8139 bench only).
import http.server, sys

body = open(sys.argv[1], "rb").read()
ver, port = sys.argv[2], int(sys.argv[3])


class H(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.send_header("X-Config-Version", ver)
        self.send_header("ETag", f'"bench-aer8139-v{ver}"')
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):
        pass


http.server.HTTPServer(("127.0.0.1", port), H).serve_forever()
