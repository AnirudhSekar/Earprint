"""Serve a local Earprint build with optional offline singing transcription."""

import argparse
import threading
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path


def load_model(folder):
    import numpy as np
    import torch
    from transformers import WhisperForConditionalGeneration, WhisperProcessor

    device = "mps" if torch.backends.mps.is_available() else "cpu"
    dtype = torch.float16 if device == "mps" else torch.float32
    torch.set_num_threads(3)
    processor = WhisperProcessor.from_pretrained(folder, local_files_only=True)
    model = (
        WhisperForConditionalGeneration.from_pretrained(
            folder, local_files_only=True, use_safetensors=True, dtype=dtype
        )
        .eval()
        .to(device)
    )

    @torch.inference_mode()
    def recognize(body):
        audio = np.frombuffer(body, dtype="<f4")
        if not np.isfinite(audio).all():
            raise ValueError("Invalid samples")
        inputs = processor(
            audio.copy(), sampling_rate=16000, return_tensors="pt", return_attention_mask=True
        )
        ids = model.generate(
            inputs.input_features.to(device, dtype=dtype),
            attention_mask=inputs.attention_mask.to(device),
            language="en",
            task="transcribe",
            max_new_tokens=60,
        )
        return processor.batch_decode(ids.cpu(), skip_special_tokens=True)[0].strip()

    return recognize


class LocalSite(SimpleHTTPRequestHandler):
    lock = threading.Lock()

    def do_POST(self):
        host = f"127.0.0.1:{self.server.server_port}"
        if (
            self.path != "/sing"
            or self.headers.get("Host") != host
            or self.headers.get("Origin") != f"http://{host}"
            or self.headers.get("Content-Type") != "application/octet-stream"
        ):
            return self.send_error(403)
        try:
            size = int(self.headers.get("Content-Length", ""))
        except ValueError:
            return self.send_error(400)
        if not 64000 <= size <= 16 * 64000 or size % 4:
            return self.send_error(400)
        self.connection.settimeout(10)
        data = self.rfile.read(size)
        if len(data) != size:
            return self.send_error(400)
        try:
            with self.lock:
                text = self.server.recognize(data).encode()
        except (RuntimeError, ValueError):
            return self.send_error(422)
        self.send_response(200)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Content-Length", str(len(text)))
        self.end_headers()
        self.wfile.write(text)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", type=Path, required=True)
    parser.add_argument("--site", type=Path, default=Path("web/dist"))
    parser.add_argument("--port", type=int, default=8798)
    args = parser.parse_args()
    if not (args.site / "words.dat").is_file() or not (args.site / "index.html").is_file():
        parser.error("Use the static release directory with words.dat")
    handler = partial(LocalSite, directory=str(args.site))
    with ThreadingHTTPServer(("127.0.0.1", args.port), handler) as server:
        server.recognize = load_model(args.model)
        print(f"Serving http://127.0.0.1:{server.server_port}", flush=True)
        server.serve_forever()


if __name__ == "__main__":
    main()
