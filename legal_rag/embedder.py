# -*- coding: utf-8 -*-
"""
嵌入模型封装：优先 BGE-M3，未安装依赖时降级为确定性哈希伪向量，保证Demo本地可跑通。
"""
import hashlib
from typing import List
import config


def _hash_embed(text: str, dim: int) -> List[float]:
    """离线降级伪向量：确定性哈希，同一文本向量一致，仅供Demo流程演示。"""
    vec = [0.0] * dim
    for tok in [text[i:i + 4] for i in range(0, len(text), 4)]:
        h = int(hashlib.md5(tok.encode("utf-8")).hexdigest(), 16)
        vec[h % dim] += 1.0
    norm = sum(v * v for v in vec) ** 0.5 or 1.0
    return [v / norm for v in vec]


class Embedder:
    """BGE-M3 嵌入（模型无关：可通过环境变量替换为本地部署的 embedding 服务）

    ⚠️ 安全规则：本类**只加载本地已缓存的模型权重**，任何情况下都不联网下载模型，
    更不访问任何政府/司法网站。若本地无权重则直接降级为哈希伪向量，保证离线可跑。
    """

    def __init__(self):
        self.backend = "hash"  # 降级后端
        self._model = None
        try:
            # 强制 local_files_only：权重未在本地缓存时直接抛错降级，绝不发起下载
            from huggingface_hub import snapshot_download
            snapshot_download(config.EMBEDDING_MODEL, local_files_only=True)
            from sentence_transformers import SentenceTransformer
            try:
                self._model = SentenceTransformer(config.EMBEDDING_MODEL, local_files_only=True)
            except TypeError:  # 旧版本不支持该参数，前面已校验过本地缓存存在
                self._model = SentenceTransformer(config.EMBEDDING_MODEL)
            self.backend = config.EMBEDDING_MODEL.rsplit("/", 1)[-1]  # 实际加载的本地模型名
        except Exception:
            # 未安装 sentence-transformers 或本地无模型权重时降级为哈希伪向量
            self._model = None

    def embed(self, texts: List[str]) -> List[List[float]]:
        if self._model is not None:
            return self._model.encode(texts, normalize_embeddings=True).tolist()
        return [_hash_embed(t, config.EMBED_DIM) for t in texts]
