from app.advice import load_advice_documents
from app.settings import Settings
from app.storage import SQLiteStorage


def init_data() -> dict[str, object]:
    settings = Settings.from_env()
    storage = SQLiteStorage(settings.db_path)
    storage.initialize()
    documents = load_advice_documents()
    return {
        "storage": settings.db_path,
        "advice_documents": len(documents),
        "initialized": True,
    }


if __name__ == "__main__":
    print(init_data())
