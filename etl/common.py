import os
from datetime import datetime, timezone
from pymongo import MongoClient

def get_mongo():
    mongo_uri = os.getenv("MONGO_URI")
    mongo_db = os.getenv("MONGO_DB", "principal")
    if not mongo_uri:
        raise RuntimeError("Falta MONGO_URI en env")
    client = MongoClient(mongo_uri)
    return client[mongo_db]

def base_doc(dataset: str, source_url: str, extra: dict | None = None):
    doc = {
        "dataset": dataset,
        "source_url": source_url,
        "ingested_at": datetime.now(timezone.utc),
    }
    if extra:
        doc.update(extra)
    return doc