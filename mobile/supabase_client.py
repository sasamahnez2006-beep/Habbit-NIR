import os
from pathlib import Path

from dotenv import load_dotenv
from supabase import create_client


# Загружаем настройки из .env
env_path = Path(__file__).resolve().parent.parent / ".env"
load_dotenv(env_path)

SUPABASE_URL = os.getenv("SUPABASE_URL")
SUPABASE_KEY = os.getenv("SUPABASE_KEY")

if not SUPABASE_URL or not SUPABASE_KEY:
    raise ValueError(
        "Не найдены SUPABASE_URL или SUPABASE_KEY в файле .env"
    )


# Создаём подключение
supabase = create_client(
    SUPABASE_URL,
    SUPABASE_KEY,
)