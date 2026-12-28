"""RSS of the dense e5 session before and after embedding a corpus-sized batch stream."""

import json
import sys

import onnxruntime as ort

from vigie.config import Settings
from vigie.retrieval.embeddings import FastEmbedEmbedder


def rss():
    with open("/proc/self/status") as status:
        for line in status:
            if line.startswith(("VmRSS", "VmHWM")):
                yield line.split()[0][:-1], int(line.split()[1]) // 1024


batch = int(sys.argv[1])
arena = sys.argv[2] == "on"
orig = ort.SessionOptions


class Opts(orig):
    def __init__(self):
        super().__init__()
        self.enable_cpu_mem_arena = arena


ort.SessionOptions = Opts
emb = FastEmbedEmbedder.from_settings(Settings())
emb.embed_query("warm up")
before = dict(rss())
text = " ".join(
    ["Les entités financières disposent d'un cadre de gestion du risque lié aux TIC solide."] * 40
)
for _ in range(1291 // batch):
    emb.embed_passages([text] * batch) if hasattr(emb, "embed_passages") else emb.embed_documents(
        [text] * batch
    )
after = dict(rss())
print(json.dumps({"batch": batch, "arena": arena, "before": before, "after": after}))
