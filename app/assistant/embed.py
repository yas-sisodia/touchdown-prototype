"""Text to vectors with bge-small-en-v1.5 (English, 384 numbers, 66 MB, MIT licence) on the CPU.

`python -m app.assistant.embed` downloads the model; the hosting container does that when it is built.
"""
import hashlib
import os
import threading

import httpx
import numpy as np

REVISION = "aa8f8b060edb00e03bfdd08813a2949946c8ba55"
SOURCE = f"https://huggingface.co/Qdrant/bge-small-en-v1.5-onnx-Q/resolve/{REVISION}/"
FILES = {"model_optimized.onnx": "51f1bd0addd6e859e42c2c8021a5e5461385bb676a649f4b269aa445449f2431",
         "tokenizer.json": "d241a60d5e8f04cc1b2b3e9ef7a4921b27bf526d9f6050ab90f9267a1f9e5c66"}
FOLDER = os.environ.get("TOUCHDOWN_MODEL_DIR", os.path.join(os.path.dirname(__file__), "..", "..", "data", "models"))
SIZE = 384


def download(folder: str = FOLDER) -> None:
    os.makedirs(folder, exist_ok=True)
    for name, want in FILES.items():
        path = os.path.join(folder, name)
        if os.path.exists(path):
            continue
        digest = hashlib.sha256()
        with httpx.stream("GET", SOURCE + name, follow_redirects=True, timeout=60) as r, open(path + ".part", "wb") as f:
            r.raise_for_status()
            for chunk in r.iter_bytes():
                digest.update(chunk)
                f.write(chunk)
        if digest.hexdigest() != want:
            os.remove(path + ".part")
            raise RuntimeError(f"{name}: the downloaded file is not the expected one")
        os.replace(path + ".part", path)


class Embedder:
    """Loads the model on first use. Settings keep memory low (about 250 MB) for small servers."""

    def __init__(self, folder: str = FOLDER):
        self.folder, self.session, self.lock = folder, None, threading.Lock()

    def _load(self):
        import onnxruntime as ort
        from tokenizers import Tokenizer
        download(self.folder)
        o = ort.SessionOptions()
        o.enable_cpu_mem_arena = o.enable_mem_pattern = False
        o.intra_op_num_threads = o.inter_op_num_threads = 1
        self.tokenizer = Tokenizer.from_file(os.path.join(self.folder, "tokenizer.json"))
        self.tokenizer.no_padding()
        self.tokenizer.enable_truncation(320)
        self.session = ort.InferenceSession(os.path.join(self.folder, "model_optimized.onnx"), o,
                                            providers=["CPUExecutionProvider"])

    def __call__(self, text: str) -> np.ndarray:
        with self.lock:
            if self.session is None:
                self._load()
            ids = np.array([self.tokenizer.encode(text).ids], dtype=np.int64)
            out = self.session.run(None, {"input_ids": ids, "attention_mask": np.ones_like(ids),
                                          "token_type_ids": np.zeros_like(ids)})[0][0, 0]
        return (out / np.linalg.norm(out)).astype(np.float32)


if __name__ == "__main__":
    download()
    print("Model ready, vector size", Embedder()("test").shape[0])
