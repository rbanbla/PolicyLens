import threading
import numpy
from django.conf import settings
from django.db import connection

MODEL_DIR = settings.BASE_DIR / 'server' / 'embedding_model'
DIM = 768
MAX_TOKENS = 128  # The model was trained on sentences this long.
_lock = threading.Lock()  # One inference at a time: the container has 512MB and half a CPU.
_model = None


def enabled():
    # Vector search needs pgvector (PostgreSQL) and the model files; otherwise sources are found by word matching.
    return connection.vendor == 'postgresql' and (MODEL_DIR / 'model.onnx').exists()


def loaded():
    return _model is not None


def _load():
    global _model
    import onnxruntime
    from tokenizers import Tokenizer
    tokenizer = Tokenizer.from_file(str(MODEL_DIR / 'tokenizer.json'))
    tokenizer.enable_truncation(MAX_TOKENS)
    options = onnxruntime.SessionOptions()
    # The memory arena keeps every peak allocation; without it the process stays near 250MB.
    options.enable_cpu_mem_arena = False
    options.enable_mem_pattern = False
    options.intra_op_num_threads = 1
    # x86 AVX2 int8 matmul (U8S8) saturates: server vectors had cosine 0.89 to the laptop's (2026-11-30). U8U8 is exact; ARM ignores the key.
    options.add_session_config_entry('session.x64quantprecision', '1')
    _model = tokenizer, onnxruntime.InferenceSession(str(MODEL_DIR / 'model.onnx'), options, providers=['CPUExecutionProvider'])


def encode(texts):
    vectors = numpy.empty((len(texts), DIM), dtype=numpy.float32)
    for row, text in enumerate(texts):
        # Locked per text, so a debate's query waits for one chunk and not for a background batch (200 chunks took 12 s on a laptop).
        with _lock:
            if _model is None:
                _load()
            tokenizer, session = _model
            tokens = tokenizer.encode(text)
            mask = numpy.array([tokens.attention_mask], dtype=numpy.int64)
            hidden = session.run(None, {'input_ids': numpy.array([tokens.ids], dtype=numpy.int64), 'attention_mask': mask})[0]
        pooled = (hidden * mask[..., None]).sum(1)[0] / mask.sum()  # Mean pooling, as the model was trained.
        vectors[row] = pooled / numpy.linalg.norm(pooled)
    return vectors
