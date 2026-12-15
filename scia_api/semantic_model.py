"""Local Model2Vec inference. Only the installer has network access."""
import hashlib
import os
from pathlib import Path

REVISION = 'bf8b056651a2c21b8d2565580b8569da283cab23'
FILES = {
    'tokenizer.json': 'e67e803f624fb4d67dea1c730d06e1067e1b14d830e2c2202569e3ef0f70bb50',
    'model.safetensors': 'f65d0f325faadc1e121c319e2faa41170d3fa07d8c89abd48ca5358d9a223de2',
}


def directory():
    return Path(os.getenv('SEED_SEMANTIC_MODEL_DIR') or Path.home()/'.cache'/'seedreflections'/REVISION)


def verify(path):
    with path.open('rb') as stream:
        if hashlib.file_digest(stream, 'sha256').hexdigest() != FILES[path.name]:
            raise ValueError("Semantic model checksum mismatch")


def install():
    import tempfile
    from urllib.request import urlopen
    root = directory()
    root.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=root) as scratch:
        for name in FILES:
            if (root/name).exists():
                verify(root/name)
                continue
            target = Path(scratch)/name
            with urlopen(f'https://huggingface.co/minishlab/potion-base-8M/resolve/{REVISION}/{name}',
                         timeout=120) as response:
                target.write_bytes(response.read(32*1024**2))
            verify(target)
            target.replace(root/name)


class Encoder:
    def __init__(self):
        import numpy as np
        from tokenizers import Tokenizer
        self.np = np
        root = directory()
        for name in FILES:
            verify(root/name)
        self.tokenizer = Tokenizer.from_file(str(root/'tokenizer.json'))
        self.unknown = self.tokenizer.token_to_id('[UNK]')
        # The pinned file has one float32 tensor and an 88-byte header.
        self.weights = np.memmap(root/'model.safetensors', mode='r', dtype='<f4',
                                 offset=88, shape=(29528,256))

    def encode(self, texts):
        np = self.np
        output = np.zeros((len(texts),256), dtype=np.float32)
        for i, text in enumerate(texts):
            ids = [k for k in self.tokenizer.encode(text,add_special_tokens=False).ids if k != self.unknown]
            if ids:
                output[i] = self.weights[ids].mean(axis=0)
        return output / np.maximum(np.linalg.norm(output,axis=1,keepdims=True),1e-9)


if __name__ == '__main__':
    install()
