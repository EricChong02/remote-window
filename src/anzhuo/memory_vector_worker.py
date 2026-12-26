"""可选中文向量编码器。独立解释器运行，只使用本机文件和父进程管道。"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import sys

REVISION = "75c43b069aac4d136ba6bc1122f995fedcfd2781"
FILES = {
    "tokenizer.json": "48cea5d44424912a6fd1ea647bf4fe50b55ab8b1e5879c3275f80e339e8fae26",
    "model_quantized.onnx": "15b717c382bcb518ba457b93ea6850ede7f4f1cd8937454aa06972366cd19bcc",
}
DIMENSIONS = 512


def verify(path: Path) -> None:
    with path.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    if digest != FILES[path.name]:
        raise ValueError("向量模型文件校验失败")


def main(root: Path) -> None:
    os.environ["HF_HUB_OFFLINE"] = "1"
    os.environ["TOKENIZERS_PARALLELISM"] = "false"
    for name in FILES:
        verify(root / name)

    import numpy as np
    import onnxruntime as ort
    from tokenizers import Tokenizer

    ort.disable_telemetry_events()
    options = ort.SessionOptions()
    options.intra_op_num_threads = 3
    options.inter_op_num_threads = 1
    options.add_session_config_entry("session.intra_op.allow_spinning", "0")
    model = ort.InferenceSession(str(root / "model_quantized.onnx"), sess_options=options,
                                 providers=["CPUExecutionProvider"])
    tokenizer = Tokenizer.from_file(str(root / "tokenizer.json"))
    tokenizer.enable_truncation(max_length=256)
    tokenizer.enable_padding()

    def encode(texts):
        batch = tokenizer.encode_batch(texts)
        inputs = {k: np.asarray([getattr(row, attr) for row in batch], dtype=np.int64)
                  for k, attr in (("input_ids", "ids"), ("attention_mask", "attention_mask"),
                                  ("token_type_ids", "type_ids"))}
        vectors = model.run(None, inputs)[0][:, 0, :].copy()
        norms = np.linalg.norm(vectors, axis=1, keepdims=True)
        if vectors.shape != (len(texts), DIMENSIONS) or not np.isfinite(norms).all() or (norms <= 0).any():
            raise ValueError("向量形状或数值异常")
        return vectors / norms

    # 只保留向量和不含原文的版本标识。单次请求的文本及查询向量在返回后释放。
    cache = {}

    def handle(request):
        if "keep" in request:
            for key in cache.keys() - set(request["keep"]):
                del cache[key]
            return len(cache)
        if "add" in request:
            keys, texts = zip(*request["add"])
            for key, vector in zip(keys, encode(list(texts))):
                cache[key] = vector.copy()
            return len(cache)
        # 先取出已获准的子集，再计算相似度。不能先全库打分再靠排名剔除越界记录。
        query = encode(["为这个句子生成表示以用于检索相关文章：" + request["query"]])[0]
        results = []
        # 与前面的词面命中会有重合，取足可供去重的候选。原始问答单独限额。
        for group, limit in zip(request["groups"], (32, 4)):
            keys = [key for key in group if key in cache]
            if keys:
                sims = np.stack([cache[k] for k in keys]) @ query
                results.extend((keys[i], float(sims[i])) for i in np.argsort(-sims, kind="stable")[:limit])
        return results

    for line in sys.stdin.buffer:
        result = handle(json.loads(line))
        del line
        print(json.dumps(result, allow_nan=False), flush=True)


if __name__ == "__main__":
    main(Path(sys.argv[1]))
