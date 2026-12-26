"""Offline BGE with a project-specific, content-addressed Chroma collection."""
import hashlib
import json
import os
from functools import lru_cache
from pathlib import Path
from threading import RLock

ROOT = Path(__file__).resolve().parent
MODEL = "BAAI/bge-small-zh-v1.5"
LOCK = RLock()


@lru_cache(maxsize=1)
def engine():
    os.environ.setdefault("ANONYMIZED_TELEMETRY", "False")
    cache = Path(os.getenv("BGE_CACHE", ROOT.parent/"lab5"/".model_cache")).resolve()
    if not cache.is_dir():
        raise FileNotFoundError("没有本地 BGE 缓存")
    import chromadb
    from fastembed import TextEmbedding
    model = TextEmbedding(model_name=MODEL, cache_dir=str(cache), local_files_only=True, threads=3)
    db = chromadb.PersistentClient(path=str(ROOT/"data"/"weather-chroma"))
    return model, db


@lru_cache(maxsize=4)
def index(texts):
    model, db = engine()
    digest = hashlib.sha256(json.dumps([MODEL, texts],ensure_ascii=False).encode()).hexdigest()
    collection = db.get_or_create_collection("weather_"+digest[:20], embedding_function=None,
                                              metadata={"hnsw:space":"cosine"})
    if collection.count()!=len(texts):
        embeddings = [v.tolist() for v in model.passage_embed(list(texts))]
        collection.upsert(ids=list(map(str,range(len(texts)))),documents=list(texts),embeddings=embeddings)
    return collection


def dense(question,cards):
    with LOCK:
        collection = index(tuple(tag+"。"+body for tag,body,*_ in cards))
        model, _ = engine()
        vector = next(model.query_embed(question))
        result = collection.query(query_embeddings=[vector.tolist()],n_results=min(5,len(cards)))
        return [(int(key),round(1-distance,5)) for key,distance in zip(result["ids"][0],result["distances"][0])]


def hybrid(question,cards,sparse):
    """Combine ranks, retain lexical evidence and reject weak dense-only matches."""
    scores = dense(question,cards)
    if not sparse and scores[0][1]<.53:
        return []
    ranks = {hit["text"]:i for i,hit in enumerate(sparse)}
    hits = []
    for i,(key,similarity) in enumerate(scores):
        _,body,title,url = cards[key]
        rank = ranks.get(body)
        if rank is None and similarity < max(.53,scores[0][1]-.075):
            continue
        value = (1/(2+rank) if rank is not None else 0)+1/(3+i)
        hits.append(dict(source=title,text=body,url=url,cosine=similarity,score=round(value,5)))
    present = {h["text"] for h in hits}
    for h in sparse:
        if h["text"] not in present:
            hits.append(dict(h,score=1/(2+ranks[h["text"]])))
    return sorted(hits,key=lambda h:-h["score"])[:3]
