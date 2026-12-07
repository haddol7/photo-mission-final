"""Serve the current photo-mission gallery on this PC."""
from argparse import ArgumentParser
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

GALLERY = Path(__file__).resolve().parents[2] / "사진미션_테스트_갤러리"


class GalleryHandler(SimpleHTTPRequestHandler):
    def end_headers(self):
        self.send_header("X-Photo-Mission-Gallery", "1")
        self.send_header("Cache-Control", "no-cache")
        super().end_headers()

    def list_directory(self, path):
        self.send_error(404)


if __name__ == "__main__":
    parser = ArgumentParser()
    parser.add_argument("--port", type=int, choices=(8567, 18567), default=8567)
    port = parser.parse_args().port
    if not (GALLERY / "index.html").is_file():
        raise SystemExit(f"Gallery index missing in {GALLERY}")
    with ThreadingHTTPServer(
        ("127.0.0.1", port), partial(GalleryHandler, directory=str(GALLERY))
    ) as server:
        server.serve_forever()
