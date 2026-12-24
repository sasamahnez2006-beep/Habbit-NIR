import asyncio
import random
import sqlite3
from datetime import date, datetime, timedelta
from pathlib import Path
import hashlib
import hmac
import secrets
import flet as ft
import time
from supabase_client import supabase

# База данных находится в корне проекта UNHABIT
DB_PATH = Path(__file__).resolve().parent.parent / "unhabit.db"
LEGACY_DB_PATH = DB_PATH
AUTH_DB_PATH = Path(__file__).resolve().parent.parent / "accounts.db"
SESSION_PATH = Path(__file__).resolve().parent.parent / "session.txt"


# ---------------- DATABASE ----------------

def get_db():
    return sqlite3.connect(DB_PATH)


def init_db():
    with get_db() as db:
        db.execute("""
            CREATE TABLE IF NOT EXISTS visits (
                visit_date TEXT PRIMARY KEY
            )
        """)

        db.execute("""
            CREATE TABLE IF NOT EXISTS habits (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                goal_days INTEGER NOT NULL DEFAULT 30,
                created_at TEXT NOT NULL
            )
        """)

        db.execute("""
            CREATE TABLE IF NOT EXISTS habit_logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                habit_id INTEGER NOT NULL,
                log_date TEXT NOT NULL,
                status TEXT NOT NULL,
                UNIQUE(habit_id, log_date),
                FOREIGN KEY(habit_id) REFERENCES habits(id)
            )
        """)

        db.execute("""
            CREATE TABLE IF NOT EXISTS game_results (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                game_name TEXT NOT NULL,
                score INTEGER NOT NULL,
                rounds INTEGER NOT NULL,
                played_at TEXT NOT NULL
            )
        """)
        db.execute("""
            CREATE TABLE IF NOT EXISTS focus_attempts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                reaction_time INTEGER NOT NULL,
                played_at TEXT NOT NULL
            )
        """)

        db.execute(
            "INSERT OR IGNORE INTO visits (visit_date) VALUES (?)",
            (date.today().isoformat(),)
        )

def init_auth_db():
    with sqlite3.connect(AUTH_DB_PATH) as db:
        db.execute("""
            CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                username TEXT NOT NULL,
                email TEXT NOT NULL UNIQUE COLLATE NOCASE,
                password_hash TEXT NOT NULL,
                password_salt TEXT NOT NULL,
                created_at TEXT NOT NULL
            )
        """)

def hash_password(password):
    salt = secrets.token_bytes(16)

    password_hash = hashlib.pbkdf2_hmac(
        "sha256",
        password.encode(),
        salt,
        200_000,
    )

    return password_hash.hex(), salt.hex()


def register_user(username, email, password):
    password_hash, salt = hash_password(password)

    try:
        with sqlite3.connect(AUTH_DB_PATH) as db:
            cursor = db.execute(
                """
                INSERT INTO users (
                    username,
                    email,
                    password_hash,
                    password_salt,
                    created_at
                )
                VALUES (?, ?, ?, ?, CURRENT_TIMESTAMP)
                """,
                (
                    username.strip(),
                    email.strip().lower(),
                    password_hash,
                    salt,
                ),
            )

            return cursor.lastrowid, None

    except sqlite3.IntegrityError:
        return None, "Этот email уже зарегистрирован"


def login_user(email, password):
    with sqlite3.connect(AUTH_DB_PATH) as db:
        user = db.execute(
            """
            SELECT id, username, password_hash, password_salt
            FROM users
            WHERE email = ?
            """,
            (email.strip().lower(),),
        ).fetchone()

    if user is None:
        return None

    user_id, username, saved_hash, salt = user

    check_hash = hashlib.pbkdf2_hmac(
        "sha256",
        password.encode(),
        bytes.fromhex(salt),
        200_000,
    ).hex()

    if hmac.compare_digest(saved_hash, check_hash):
        return {
            "id": user_id,
            "username": username,
        }

    return None

def save_session(user_id):
    SESSION_PATH.write_text(str(user_id), encoding="utf-8")


def load_session():
    if not SESSION_PATH.exists():
        return None

    try:
        user_id = int(SESSION_PATH.read_text(encoding="utf-8").strip())

        with sqlite3.connect(AUTH_DB_PATH) as db:
            user = db.execute(
                """
                SELECT id, username
                FROM users
                WHERE id = ?
                """,
                (user_id,),
            ).fetchone()

        if user is None:
            return None

        return {
            "id": user[0],
            "username": user[1],
        }

    except (ValueError, OSError):
        return None

def activate_user_database(user_id):
    global DB_PATH

    if user_id == 1:
        DB_PATH = LEGACY_DB_PATH
    else:
        DB_PATH = LEGACY_DB_PATH.with_name(
            f"unhabit_user_{user_id}.db"
        )

    init_db()

def get_habits(user_id):
    response = (
        supabase.table("habits")
        .select("id, name, goal_days")
        .eq("user_id", user_id)
        .order("id", desc=True)
        .execute()
    )

    return [
        (
            habit["id"],
            habit["name"],
            habit["goal_days"],
        )
        for habit in response.data
    ]


def add_habit(name, goal, user_id):
    supabase.table("habits").insert({
        "name": name,
        "goal_days": goal,
        "user_id": user_id,
    }).execute()


def save_log(habit_id, status, user_id):
    supabase.table("habit_logs").upsert(
        {
            "user_id": user_id,
            "habit_id": habit_id,
            "status": status,
            "log_date": date.today().isoformat(),
        },
        on_conflict="habit_id,log_date",
    ).execute()

def get_habit_streak(habit_id, user_id):
    response = (
        supabase.table("habit_logs")
        .select("log_date, status")
        .eq("user_id", user_id)
        .eq("habit_id", habit_id)
        .execute()
    )

    logs = {
        log["log_date"]: log["status"]
        for log in response.data
    }

    current = date.today()

    if logs.get(current.isoformat()) == "relapse":
        return 0

    if logs.get(current.isoformat()) != "success":
        current -= timedelta(days=1)

    streak = 0

    while logs.get(current.isoformat()) == "success":
        streak += 1
        current -= timedelta(days=1)

    return streak


def get_visit_streak(user_id):
    response = (
        supabase.table("visits")
        .select("visit_date")
        .eq("user_id", user_id)
        .order("visit_date", desc=True)
        .execute()
    )

    visits = {
        visit["visit_date"]
        for visit in response.data
    }

    current = date.today()
    streak = 0

    while current.isoformat() in visits:
        streak += 1
        current -= timedelta(days=1)

    return streak

def save_visit(user_id):
    supabase.table("visits").upsert(
        {
            "user_id": user_id,
            "visit_date": date.today().isoformat(),
        },
        on_conflict="user_id,visit_date",
    ).execute()

def get_total_success(habit_id, user_id):
    response = (
        supabase.table("habit_logs")
        .select("id", count="exact")
        .eq("user_id", user_id)
        .eq("habit_id", habit_id)
        .eq("status", "success")
        .execute()
    )

    return response.count or 0


def save_game_result(game_name, score, rounds, user_id):
    supabase.table("game_results").insert({
        "user_id": user_id,
        "game_name": game_name,
        "score": score,
        "rounds": rounds,
    }).execute()

def get_memory_record(user_id):
    response = (
        supabase.table("game_results")
        .select("score")
        .eq("user_id", user_id)
        .eq("game_name", "MEMORY")
        .order("score", desc=True)
        .limit(1)
        .execute()
    )

    if not response.data:
        return 0

    return response.data[0]["score"] or 0


# ---------------- APPLICATION ----------------

def main(page: ft.Page):
    init_auth_db()

    current_user = load_session()
    auth_screen_type = "login"

    register_error = ""
    login_error = ""

    if current_user is not None:
        activate_user_database(current_user["id"])

    page.title = "UNHABIT"
    page.theme_mode = ft.ThemeMode.DARK
    page.bgcolor = "#090909"
    page.padding = 0
    page.window.width = 430
    page.window.height = 850

    selected_index = 0
    section_selected = False
    drag_index = 0
    drag_active = False

    # Состояние игры MEMORY
    game_active = False
    game_score = 0
    game_rounds = 0
    game_sequence = []
    game_input_index = 0
    game_showing_sequence = False
    game_message = None
    game_started_at = None
    game_seconds_left = 300
    game_task_id = 0
    game_session_id = 0
    game_tiles = []
    focus_active = False
    focus_can_tap = False
    focus_round = 0
    focus_score = 0
    focus_message = "Жди сигнала и нажимай на кнопку."
    focus_task_id = 0
    focus_signal_time = None
    focus_times = []
    focus_finished = False
    focus_last_average = 0
    focus_last_best = 0

    # Состояние игры RELAX
    relax_active = False
    relax_cycle = 0
    relax_phase = "Вдох"
    relax_seconds = 4
    relax_task_id = 0
    relax_circle_size = 140
    relax_circle = None
    relax_timer_text = None
    relax_phase_text = None
    relax_cycle_text = None

    def section_title(text):
        return ft.Text(
            text,
            size=12,
            weight=ft.FontWeight.BOLD,
            color="#999999",
        )

    def card(content):
        return ft.Container(
            content=content,
            bgcolor="#191919",
            padding=20,
            border_radius=16,
        )

    def stat(value, label):
        return ft.Container(
            content=ft.Column(
                [
                    ft.Text(
                        str(value),
                        size=28,
                        weight=ft.FontWeight.BOLD,
                    ),
                    ft.Text(label, size=10, color="#888888"),
                ],
                spacing=5,
            ),
            bgcolor="#191919",
            padding=18,
            border_radius=15,
            expand=True,
        )

    # ---------------- HOME ----------------

    def home_screen():
        habits = get_habits(current_user["id"])
        visit_streak = get_visit_streak(current_user["id"])

        controls = [
            ft.Text(
                "Добро пожаловать",
                size=28,
                weight=ft.FontWeight.BOLD,
                color="#FFFFFF",
            ) if not section_selected else ft.Container(),

            ft.Text("UNHABIT.", size=34, weight=ft.FontWeight.BOLD),
            ft.Text(
                "TAKE CONTROL OF YOURSELF",
                size=10,
                color="#777777",
            ),
            ft.Container(height=15),
            card(
                ft.Column(
                    [
                        section_title("ТВОЯ СЕРИЯ ПОСЕЩЕНИЙ"),
                        ft.Text(
                            f"{visit_streak:02d}",
                            size=65,
                            weight=ft.FontWeight.BOLD,
                        ),
                        ft.Text("ДНЕЙ ПОДРЯД", color="#888888"),
                    ],
                    spacing=8,
                )
            ),
        ]

        if habits:
            for habit_id, name, goal in habits:
                streak = get_habit_streak(habit_id, current_user["id"])
                progress = min(streak / goal, 1.0)

                controls.append(
                    card(
                        ft.Column(
                            [
                                section_title("ТВОЯ ПРИВЫЧКА"),
                                ft.Text(name, size=19),
                                ft.Row(
                                    [
                                        ft.Text(
                                            f"{streak} дней",
                                            size=30,
                                            weight=ft.FontWeight.BOLD,
                                        ),
                                        ft.Text(
                                            f"Цель: {goal} дней",
                                            color="#888888",
                                        ),
                                    ],
                                    alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                                ),
                                ft.ProgressBar(
                                    value=progress,
                                    color="#FFFFFF",
                                    bgcolor="#333333",
                                ),
                                ft.Button(
                                    content=ft.Text("Я УДЕРЖАЛСЯ СЕГОДНЯ"),
                                    bgcolor="#FFFFFF",
                                    color="#000000",
                                    expand=True,
                                    on_click=lambda e, hid=habit_id: mark_success(hid),
                                ),
                                ft.Button(
                                    content=ft.Text("БЫЛ СРЫВ"),
                                    bgcolor="#292929",
                                    color="#FFFFFF",
                                    expand=True,
                                    on_click=lambda e, hid=habit_id: mark_relapse(hid),
                                ),
                            ],
                            spacing=13,
                        )
                    )
                )
        else:
            controls.append(
                card(
                    ft.Column(
                        [
                            ft.Text("Пока нет привычек", size=18),
                            ft.Text(
                                "Добавь первую привычку в профиле.",
                                color="#888888",
                            ),
                            ft.Button(
                                "СОЗДАТЬ ПРИВЫЧКУ",
                                on_click=lambda e: navigate(4),
                            ),
                        ]
                    )
                )
            )

        controls.extend([
            section_title("ТВОИ РАЗДЕЛЫ"),
            ft.Text("Игры • Статистика • Достижения"),
            ft.Text("UNHABIT © 2026", size=10, color="#555555"),
        ])

        return ft.Column(
            controls=controls,
            spacing=18,
            scroll=ft.ScrollMode.AUTO,
            expand=True,
        )

    def mark_success(habit_id):
        save_log(habit_id, "success", current_user["id"])
        render()

    def mark_relapse(habit_id):
        save_log(habit_id, "relapse", current_user["id"])
        render()

    # ---------------- MEMORY GAME ----------------

    def format_time(seconds):
        return f"{seconds // 60:02d}:{seconds % 60:02d}"

    def finish_memory_game():
        nonlocal game_active, game_task_id, game_session_id

        if not game_active:
            return

        game_active = False
        game_task_id += 1  # Останавливает незавершённые анимации
        game_session_id += 1  # Останавливает таймер сессии
        save_game_result("MEMORY", game_score, game_rounds, current_user["id"])
        render()

    def exit_memory_game(e=None):
        finish_memory_game()
        navigate(1)
        # ---------------- FOCUS GAME ----------------

    def finish_focus_game(show_results=False):
        nonlocal focus_active, focus_task_id
        nonlocal focus_finished, focus_last_average, focus_last_best

        if not focus_active:
            return

        focus_active = False
        focus_task_id += 1

        if focus_times:
            focus_last_average = round(
                sum(focus_times) / len(focus_times)
            )
            focus_last_best = min(focus_times)
        else:
            focus_last_average = 0
            focus_last_best = 0

        focus_finished = show_results

        save_game_result("FOCUS", focus_score, focus_round, current_user["id"])

        for reaction_time in focus_times:
            supabase.table("focus_attempts").insert({
                "user_id": current_user["id"],
                "reaction_time": reaction_time,
            }).execute()

        render()

    def exit_focus_game(e=None):
        finish_focus_game()
        navigate(1)

    async def focus_next_trial(task_id):
        nonlocal focus_can_tap, focus_message, focus_signal_time

        focus_can_tap = False
        focus_message = "ЖДИ СИГНАЛА..."
        render()

        await asyncio.sleep(random.uniform(1.5 , 4.5))

        if not focus_active or task_id != focus_task_id:
            return

        focus_signal_time = time.perf_counter()

        focus_can_tap = True
        focus_message = "СЕЙЧАС! НАЖМИ!"
        render()
    async def focus_next_trial_after_message(task_id):
        await asyncio.sleep(1.5)

        if not focus_active or task_id != focus_task_id:
            return

        await focus_next_trial(task_id)

    def focus_button_clicked(e=None):
        nonlocal focus_can_tap, focus_score
        nonlocal focus_round, focus_message, focus_times

        if not focus_active:
            return

        if not focus_can_tap:
            focus_score = max(0, focus_score - 100)
            focus_round += 1
            focus_message = "ПРОИГРЫШ! -100 ОЧКОВ"

            if focus_round >= 10:
                finish_focus_game(show_results=True)
                return

            render()
            page.run_task(
                focus_next_trial_after_message,
                focus_task_id
            )
            return

        reaction_time = int(
            (time.perf_counter() - focus_signal_time) * 1000
        )

        focus_can_tap = False
        focus_times.append(reaction_time)

        # Чем быстрее реакция, тем больше очков
        points = max(0, 1000 - reaction_time)
        focus_score += points
        focus_round += 1

        if focus_round >= 10:
            finish_focus_game(show_results=True)
            return

        focus_message = (
            f"{reaction_time} мс | +{points} очков"
        )

        render()
        page.run_task(focus_next_trial, focus_task_id)

    async def begin_focus_game(e=None):
        nonlocal focus_active, focus_can_tap
        nonlocal focus_round, focus_score, focus_message
        nonlocal focus_task_id
        nonlocal focus_finished, focus_times

        if focus_active or game_active:
            return

        focus_active = True
        focus_can_tap = False
        focus_round = 0
        focus_score = 0
        focus_finished = False
        focus_times = []
        focus_message = "Приготовься..."
        focus_task_id += 1

        current_task = focus_task_id
        render()

        await asyncio.sleep(1)

        await focus_next_trial(current_task)

    def focus_screen():
        return ft.Column(
            [
                ft.Row(
                    [
                        ft.Text("FOCUS", size=26, weight=ft.FontWeight.BOLD),
                        ft.Button("ВЫЙТИ", on_click=exit_focus_game),
                    ],
                    alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                ),
                ft.Text(f"Раунд: {focus_round}/10", size=18),
                ft.Text(f"Очки: {focus_score}", size=18),
                ft.Container(height=30),
                ft.Text(
                    focus_message,
                    size=22,
                    weight=ft.FontWeight.BOLD,
                    text_align=ft.TextAlign.CENTER,
                ),
                ft.Button(
                    "НАЖАТЬ",
                    on_click=focus_button_clicked,
                    width=250,
                    height=100,
                ),
                ft.Text(
                    "Нажимай только тогда, когда появится сигнал.",
                    color="#888888",
                    text_align=ft.TextAlign.CENTER,
                ),
            ],
            horizontal_alignment=ft.CrossAxisAlignment.CENTER,
            spacing=20,
        )
    def focus_result_screen():
        return ft.Container(
            content=ft.Column(
                [
                    section_title("ТРЕНИРОВКА ЗАВЕРШЕНА"),

                    ft.Text(
                        "ТВОЯ РЕАКЦИЯ",
                        size=28,
                        weight=ft.FontWeight.BOLD,
                    ),

                    ft.Text(
                        f"{focus_last_average} мс",
                        size=42,
                        weight=ft.FontWeight.BOLD,
                    ),

                    ft.Text(
                        "СРЕДНЕЕ ВРЕМЯ РЕАКЦИИ",
                        color="#888888",
                    ),

                    ft.Divider(),

                    ft.Text(
                        f"{focus_last_best} мс",
                        size=30,
                        weight=ft.FontWeight.BOLD,
                    ),

                    ft.Text(
                        "ЛУЧШАЯ РЕАКЦИЯ",
                        color="#888888",
                    ),

                    ft.Text(
                        f"Набрано очков: {focus_score}",
                        size=18,
                    ),

                    ft.Text(
                        f"Завершено раундов: {focus_round}/10",
                        color="#888888",
                    ),

                    ft.Button(
                        "НАЗАД К ИГРАМ",
                        on_click=back_from_focus_results,
                    ),
                ],
                horizontal_alignment=ft.CrossAxisAlignment.CENTER,
                spacing=15,
            ),
            padding=24,
        )
    def back_from_focus_results(e=None):
        nonlocal focus_finished

        focus_finished = False
        navigate(1)
    def memory_screen():
        nonlocal game_tiles

        record = get_memory_record(current_user["id"])
        timer_text = ft.Text(
            f"ОСТАЛОСЬ: {format_time(game_seconds_left)}",
            color="#AAAAAA",
            size=12,
        )
        score_text = ft.Text(
            f"ОЧКИ: {game_score}     РАУНДЫ: {game_rounds}",
            size=15,
            weight=ft.FontWeight.BOLD,
        )
        message_text = ft.Text(
            game_message or "Запомни порядок подсветки и повтори его.",
            color="#BBBBBB",
            text_align=ft.TextAlign.CENTER,
        )

        tiles = []
        for tile_index in range(9):
            button = ft.Button(
                content=ft.Text(str(tile_index + 1), size=18),
                bgcolor="#242424",
                color="#FFFFFF",
                expand=True,
                height=76,
                on_click=lambda e, index=tile_index: memory_tile_clicked(index),
            )
            tiles.append(button)

        game_tiles = tiles

        grid = ft.Column(
            [
                ft.Row(tiles[0:3], spacing=8),
                ft.Row(tiles[3:6], spacing=8),
                ft.Row(tiles[6:9], spacing=8),
            ],
            spacing=8,
        )

        return ft.Column(
            [
                ft.Row(
                    [
                        ft.Text("MEMORY.", size=30, weight=ft.FontWeight.BOLD),
                        ft.Button("ВЫЙТИ", on_click=exit_memory_game),
                    ],
                    alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                ),
                timer_text,
                score_text,
                ft.Text(f"ЛИЧНЫЙ РЕКОРД: {record}", color="#888888", size=11),
                ft.Container(height=12),
                grid,
                ft.Container(height=8),
                message_text,
            ],
            spacing=16,
            horizontal_alignment=ft.CrossAxisAlignment.CENTER,
            expand=True,
        )

    def update_game_view():
        # Обновляет экран игры без пересоздания кнопок и сброса состояния
        if not game_active:
            return
        page.update()

    async def show_sequence(task_id):
        nonlocal game_showing_sequence, game_message, game_input_index

        game_showing_sequence = True
        game_input_index = 0
        game_message = "Смотри внимательно..."
        render()

        for tile_index in game_sequence:
            if not game_active or task_id != game_task_id:
                return

            game_tiles[tile_index].bgcolor = "#FFFFFF"
            game_tiles[tile_index].color = "#000000"
            page.update()
            await asyncio.sleep(0.55)

            if not game_active or task_id != game_task_id:
                return

            game_tiles[tile_index].bgcolor = "#242424"
            game_tiles[tile_index].color = "#FFFFFF"
            page.update()
            await asyncio.sleep(0.2)

        if not game_active or task_id != game_task_id:
            return

        game_showing_sequence = False
        game_message = "Теперь повтори последовательность."
        render()

    async def start_memory_round():
        nonlocal game_sequence, game_showing_sequence, game_input_index
        nonlocal game_message, game_task_id

        if not game_active:
            return

        game_task_id += 1
        task_id = game_task_id

        # Последовательность увеличивается на одну плитку каждый раунд
        sequence_length = min(2 + game_rounds, 9)
        game_sequence = random.sample(range(9), sequence_length)
        game_input_index = 0
        game_showing_sequence = True
        game_message = f"РАУНД {game_rounds + 1}: запомни {sequence_length} плитки."
        render()

        await asyncio.sleep(0.7)
        if game_active and task_id == game_task_id:
            await show_sequence(task_id)

    def memory_tile_clicked(tile_index):
        nonlocal game_input_index, game_score, game_rounds, game_message

        if not game_active or game_showing_sequence:
            return

        if tile_index != game_sequence[game_input_index]:
            game_message = "Не совсем! Начинаем следующий раунд."
            game_rounds += 0
            render()
            # Ошибка завершает текущую попытку; очки сохраняются.
            finish_memory_game()
            navigate(1)
            return

        game_input_index += 1

        if game_input_index >= len(game_sequence):
            game_score += len(game_sequence) * 10
            game_rounds += 1
            game_message = "Отлично! Следующий раунд будет сложнее."
            render()
            page.run_task(next_round_after_pause)

    async def next_round_after_pause():
        await asyncio.sleep(0.8)
        if game_active:
            await start_memory_round()

    async def memory_timer(session_id):
        nonlocal game_seconds_left, game_message

        while game_active and session_id == game_session_id and game_seconds_left > 0:
            await asyncio.sleep(1)
            if not game_active or session_id != game_session_id:
                return

            game_seconds_left -= 1
            if game_seconds_left <= 0:
                game_message = "Время вышло! Результат сохранён."
                finish_memory_game()
                navigate(1)
                return

            page.update()

    async def begin_memory_game(e=None):
        nonlocal game_active, game_score, game_rounds, game_sequence
        nonlocal game_input_index, game_showing_sequence, game_message
        nonlocal game_seconds_left, game_task_id, game_session_id

        if game_active:
            return

        game_active = True
        game_score = 0
        game_rounds = 0
        game_sequence = []
        game_input_index = 0
        game_showing_sequence = True
        game_message = "Приготовься..."
        game_seconds_left = 300
        game_task_id += 1
        game_session_id += 1
        timer_id = game_session_id

        render()
        page.run_task(memory_timer, timer_id)
        await asyncio.sleep(0.5)

        if game_active:
            await start_memory_round()

    # ---------------- GAMES ----------------
    def begin_relax_game(e=None):
        nonlocal relax_active, relax_cycle
        nonlocal relax_phase, relax_seconds, relax_task_id
        nonlocal relax_circle_size

        relax_active = True
        relax_cycle = 0
        relax_phase = "Вдох"
        relax_seconds = 4
        relax_circle_size = 140
        if relax_circle is not None:
            relax_circle.width = 140
            relax_circle.height = 140
        relax_task_id += 1

        render()

        page.run_task(relax_breathing, relax_task_id)
        
    def relax_screen():
        nonlocal relax_circle, relax_timer_text
        nonlocal relax_phase_text, relax_cycle_text

        relax_timer_text = ft.Text(
            str(relax_seconds),
            size=40,
            weight=ft.FontWeight.BOLD,
        )

        relax_circle = ft.Container(
            content=relax_timer_text,
            width=140,
            height=140,
            alignment=ft.Alignment.CENTER,
            bgcolor="#35355C",
            border_radius=1000,
            animate=ft.Animation(
                4000,
                ft.AnimationCurve.EASE_IN_OUT,
            ),
        )

        relax_cycle_text = ft.Text(
            f"ЦИКЛ {relax_cycle + 1} / 5",
            color="#888888",
        )

        relax_phase_text = ft.Text(
            relax_phase.upper(),
            size=24,
            weight=ft.FontWeight.BOLD,
        )

        return ft.Container(
            content=ft.Column(
                [
                    section_title("03 / RELAX"),
                    ft.Text(
                        "ДЫШИ СПОКОЙНО",
                        size=28,
                        weight=ft.FontWeight.BOLD,
                    ),
                    relax_cycle_text,
                    relax_circle,
                    relax_phase_text,
                    ft.Text(
                        "Следуй за ритмом дыхания.",
                        color="#888888",
                    ),
                    ft.Button(
                        "ЗАВЕРШИТЬ",
                        on_click=exit_relax_game,
                    ),
                ],
                horizontal_alignment=ft.CrossAxisAlignment.CENTER,
                alignment=ft.MainAxisAlignment.CENTER,
                spacing=20,
            ),
            padding=24,
            expand=True,
        )
    def exit_relax_game(e=None):
        nonlocal relax_active, relax_task_id
        nonlocal relax_circle_size

        relax_active = False
        relax_task_id += 1
        relax_circle_size = 140

        navigate(1)
    async def relax_breathing(task_id):
        nonlocal relax_cycle, relax_phase, relax_seconds

        await asyncio.sleep(0.5)

        if not relax_active or task_id != relax_task_id:
            return

        phases = [
            ("Вдох", 4, 220),
            ("Задержи дыхание", 2, 220),
            ("Выдох", 6, 140),
        ]

        while relax_active and task_id == relax_task_id:

            for phase_name, duration, circle_size in phases:

                if not relax_active or task_id != relax_task_id:
                    return

                relax_phase = phase_name
                relax_phase_text.value = phase_name.upper()

                # Настраиваем длительность анимации
                relax_circle.animate = ft.Animation(
                    duration * 1000,
                    ft.AnimationCurve.EASE_IN_OUT,
                )

                # Меняем размер только один раз за фазу
                relax_circle.width = circle_size
                relax_circle.height = circle_size

                page.update()

                # Отдельно обновляем таймер
                for second in range(duration, 0, -1):

                    if not relax_active or task_id != relax_task_id:
                        return

                    relax_seconds = second
                    relax_timer_text.value = str(second)

                    page.update()

                    await asyncio.sleep(1)

            relax_cycle += 1

            if relax_cycle >= 5:
                finish_relax_game()
                return

            relax_cycle_text.value = f"ЦИКЛ {relax_cycle + 1} / 5"
            page.update()
    def finish_relax_game():
        nonlocal relax_active, relax_task_id
        nonlocal relax_circle_size

        if not relax_active:
            return

        relax_active = False
        relax_task_id += 1
        relax_circle_size = 140

        save_game_result("RELAX", 500, 5, current_user["id"])

        render()
        navigate(1)
    def games_screen():
        return ft.Column(
            [
                ft.Text("ИГРЫ.", size=32, weight=ft.FontWeight.BOLD),
                ft.Text(
                    "ТРЕНИРУЙ СВОЁ СОЗНАНИЕ",
                    color="#888888",
                    size=11,
                ),
                card(
                    ft.Column(
                        [
                            ft.Text("01 / MEMORY", size=19),
                            ft.Text(
                                "Запоминай последовательности.",
                                color="#888888",
                            ),
                            ft.Button(
                                "НАЧАТЬ ИГРУ",
                                bgcolor="#FFFFFF",
                                color="#000000",
                                on_click=begin_memory_game,
                            ),
                        ]
                    )
                ),
                card(
                    ft.Column(
                        [
                            ft.Text("02 / FOCUS", size=19),
                            ft.Text(
                                "Упражнения на концентрацию.",
                                color="#888888",
                            ),
                            ft.Button(
                                "НАЧАТЬ ТРЕНИРОВКУ",
                                bgcolor="#FFFFFF",
                                color="#000000",
                                on_click=begin_focus_game,
                            ),
                        ]
                    )
                ),
                card(
                    ft.Column(
                        [
                            ft.Text("03 / RELAX", size=19),
                            ft.Text(
                                "Дыхание и расслабление.",
                                color="#888888",
                            ),
                            ft.Button(
                                "НАЧАТЬ ПРАКТИКУ",
                                bgcolor="#FFFFFF",
                                color="#000000",
                                on_click=begin_relax_game,
                            ),
                        ]
                    )
                ),
            ],
            spacing=18,
            scroll=ft.ScrollMode.AUTO,
            expand=True,
        )

    # ---------------- STATISTICS ----------------

    def statistics_screen():
        habits = get_habits(current_user["id"])

        controls = [
            ft.Text("СТАТИСТИКА.", size=30, weight=ft.FontWeight.BOLD),
            stat(get_visit_streak(current_user["id"]), "ДНЕЙ В ПРИЛОЖЕНИИ"),
        ]

        if habits:
            for habit_id, name, goal in habits:
                controls.extend([
                    section_title(name.upper()),
                    ft.Row(
                        [
                            stat(get_habit_streak(habit_id, current_user["id"]), "ТЕКУЩАЯ СЕРИЯ"),
                            stat(get_total_success(habit_id, current_user["id"]), "УСПЕШНЫХ ДНЕЙ"),
                        ],
                        spacing=10,
                    ),
                ])
        else:
            controls.append(
                ft.Text(
                    "Добавь привычку, чтобы начать собирать статистику.",
                    color="#888888",
                )
            )

        response = (
            supabase.table("game_results")
            .select("game_name, score")
            .eq("user_id", current_user["id"])
            .execute()
        )

        game_summary = {}

        for result in response.data:
            game_name = result["game_name"]
            score = result["score"] or 0

            if game_name not in game_summary:
                game_summary[game_name] = {
                    "count": 0,
                    "best_score": 0,
                }

            game_summary[game_name]["count"] += 1
            game_summary[game_name]["best_score"] = max(
                game_summary[game_name]["best_score"],
                score,
            )

        game_stats = [
            (name, data["count"], data["best_score"])
            for name, data in game_summary.items()
        ]

        controls.append(section_title("СТАТИСТИКА ИГР"))

        for game_name, game_count, best_score in game_stats:
            controls.extend([
                ft.Text(
                    game_name,
                    size=17,
                    weight=ft.FontWeight.BOLD,
                ),
                ft.Row(
                    [
                        stat(game_count, "ТРЕНИРОВОК"),
                        stat(best_score, "РЕКОРД ОЧКОВ"),
                    ],
                    spacing=10,
                ),
            ])

        if not game_stats:
            controls.append(
                ft.Text(
                    "Здесь появятся результаты твоих тренировок.",
                    color="#888888",
                )
            )
        

        return ft.Column(
            controls=controls,
            spacing=18,
            scroll=ft.ScrollMode.AUTO,
            expand=True,
        )

    # ---------------- ACHIEVEMENTS ----------------

    def achievements_screen():
        milestones = [7, 14, 30, 60, 100]
        habits = get_habits(current_user["id"])

        controls = [
            ft.Text("ДОСТИЖЕНИЯ.", size=30, weight=ft.FontWeight.BOLD),
            ft.Text("ТВОЙ ПУТЬ К СЕБЕ", color="#888888"),
        ]

        if habits:
            best_streak = max(
                get_habit_streak(habit[0], current_user["id"])
                for habit in habits
            )
            for days in milestones:
                unlocked = best_streak >= days

                controls.append(
                    card(
                        ft.Row(
                            [
                                ft.Text("★" if unlocked else "☆", size=30),
                                ft.Column(
                                    [
                                        ft.Text(
                                            f"{days} ДНЕЙ",
                                            weight=ft.FontWeight.BOLD,
                                        ),
                                        ft.Text(
                                            "Достижение получено"
                                            if unlocked
                                            else "Продолжай свой путь",
                                            color="#888888",
                                            size=11,
                                        ),
                                    ],
                                    expand=True,
                                ),
                            ]
                        )
                    )
                )
        else:
            controls.append(
                ft.Text("Сначала создай свою первую привычку.")
            )

        return ft.Column(
            controls=controls,
            spacing=15,
            scroll=ft.ScrollMode.AUTO,
            expand=True,
        )

    # ---------------- PROFILE ----------------

    def profile_screen():
        habit_input = ft.TextField(
            label="Название вредной привычки",
            border_color="#444444",
            focused_border_color="#FFFFFF",
        )

        goal_input = ft.TextField(
            label="Цель в днях",
            value="30",
            keyboard_type=ft.KeyboardType.NUMBER,
            border_color="#444444",
        )

        message = ft.Text("", color="#AAAAAA")
        
        def logout(e):
            nonlocal current_user, auth_screen_type

            supabase.auth.sign_out()

            current_user = None
            auth_screen_type = "login"

            if SESSION_PATH.exists():
                SESSION_PATH.unlink()

            render()

        def create_habit(e):
            name = (habit_input.value or "").strip()
            goal_text = (goal_input.value or "").strip()

            if not name:
                message.value = "Введи название привычки."
                page.update()
                return

            try:
                goal = int(goal_text)
                if goal < 1 or goal > 3650:
                    raise ValueError
            except ValueError:
                message.value = "Укажи цель от 1 до 3650 дней."
                page.update()
                return

            add_habit(name, goal, current_user["id"])
            render()

        existing = get_habits(current_user["id"])

        controls = [
            ft.Text("ПРОФИЛЬ.", size=30, weight=ft.FontWeight.BOLD),
            section_title("МОИ ПРИВЫЧКИ"),
        ]

        for habit_id, name, goal in existing:
            controls.append(
                card(
                    ft.Column(
                        [
                            ft.Text(name, size=17),
                            ft.Text(
                                f"Цель: {goal} дней",
                                color="#888888",
                            ),
                        ]
                    )
                )
            )

        controls.extend([
            section_title("НОВАЯ ПРИВЫЧКА"),
            habit_input,
            goal_input,
            ft.Button(
                "СОХРАНИТЬ ПРИВЫЧКУ",
                on_click=create_habit,
                bgcolor="#FFFFFF",
                color="#000000",
                expand=True,
            ),
            message,
            ft.Text(
                "Данные синхронизируются с облаком.",
                color="#777777",
                size=11,
            ),
            ft.Button(
                "ВЫЙТИ ИЗ АККАУНТА",
                on_click=logout,
                bgcolor="#333333",
                color="#FFFFFF",
                expand=True,
            ),
        ])

        return ft.Column(
            controls=controls,
            spacing=15,
            scroll=ft.ScrollMode.AUTO,
            expand=True,
        )

    # ---------------- NAVIGATION ----------------

    screens = [
        home_screen,
        games_screen,
        statistics_screen,
        achievements_screen,
        profile_screen,
    ]

    def navigate(index):
        nonlocal selected_index, section_selected

        selected_index = index
        section_selected = True

        render()

    def on_navigation_change(e):
        nonlocal relax_active, relax_task_id

        if game_active:
            finish_memory_game()

        if focus_active:
            finish_focus_game()

        if relax_active:
            relax_active = False
            relax_task_id += 1

        navigate(e.control.selected_index)

    
    def custom_navigation():
        nonlocal drag_index, drag_active

        nav_items = [
            (ft.Icons.HOME, "Главная"),
            (ft.Icons.GAMES, "Игры"),
            (ft.Icons.BAR_CHART, "Статистика"),
            (ft.Icons.EMOJI_EVENTS, "Награды"),
            (ft.Icons.PERSON, "Профиль"),
        ]

        bar_width = (page.width or 430) - 24
        stack_width = bar_width - 16
        item_width = stack_width / 5

        icons = []
        items = []

        for index, (icon, label) in enumerate(nav_items):
            icon_control = ft.Icon(
                icon,
                size=21,
                color="#777777",
            )
            icons.append(icon_control)

            items.append(
                ft.Container(
                    content=ft.Column(
                        [
                            ft.Container(
                                content=icon_control,
                                width=42,
                                height=38,
                                alignment=ft.Alignment.CENTER,
                            ),
                            ft.Text(
                                label,
                                size=9,
                                color="#FFFFFF" if selected_index == index else "#777777",
                            ),
                        ],
                        horizontal_alignment=ft.CrossAxisAlignment.CENTER,
                        spacing=2,
                    ),
                    expand=True,
                    alignment=ft.Alignment.CENTER,
                    padding=0,
                    on_click=lambda e, i=index: navigate(i),
                )
            )

        bubble = None

        if section_selected:
            bubble = ft.Container(
                content=ft.Icon(
                    nav_items[selected_index][0],
                    size=35,
                    color="#FFFFFF",
                ),
                width=42,
                height=42,
                bgcolor="#292929",
                border_radius=100,
                alignment=ft.Alignment.CENTER,
                left=selected_index * item_width + (item_width - 42) / 2,
                top=0,
                animate=ft.Animation(150, ft.AnimationCurve.EASE_OUT),
            )

        def move_bubble(x):
            nonlocal drag_index
            
            if bubble is None:
                return

            x = max(0, min(x, stack_width - 1))

            drag_index = min(4, int(x / item_width))

            bubble.left = drag_index * item_width + (item_width - 42) / 2

            bubble.content = ft.Icon(
                nav_items[drag_index][0],
                size=35,
                color="#FFFFFF",
            )

            bubble.update()

        def on_drag_start(e):
            nonlocal drag_active

            drag_active = True
            move_bubble(e.local_position.x)

        def on_drag_update(e):
            move_bubble(e.local_position.x)

        def on_drag_end(e):
            nonlocal drag_active

            move_bubble(e.local_position.x)
            drag_active = False

            navigate(drag_index)

        navigation_controls = [
            ft.Row(
                items,
                alignment=ft.MainAxisAlignment.START,
                vertical_alignment=ft.CrossAxisAlignment.CENTER,
                spacing=0,
            ),
        ]

        if bubble is not None:
            navigation_controls.append(bubble)

        navigation_stack = ft.Stack(
            controls=navigation_controls,
            width=stack_width,
            height=62,
        )

        return ft.Container(
            content=ft.GestureDetector(
                content=navigation_stack,
                drag_interval=0,
                on_pan_start=on_drag_start,
                on_pan_update=on_drag_update,
                on_pan_end=on_drag_end,
            ),
            width=bar_width,
            height=72,
            bgcolor="#151515",
            border_radius=24,
            padding=ft.Padding.symmetric(horizontal=8, vertical=5),
            margin=ft.Margin.only(left=12, right=12, bottom=10),
        )

    def login_screen():
        email_input = ft.TextField(
            label="EMAIL",
            width=300,
        )

        password_input = ft.TextField(
            label="ПАРОЛЬ",
            password=True,
            can_reveal_password=True,
            width=300,
        )

        error_text = ft.Text(
            login_error,
            color="#FF5555",
        )

        def submit_login(e):
            nonlocal current_user, login_error

            try:
                response = supabase.auth.sign_in_with_password({
                    "email": email_input.value or "",
                    "password": password_input.value or "",
                })

                user = response.user

                if user is None:
                    login_error = "Не удалось войти в аккаунт"
                    render()
                    return

                user_id = str(user.id)
                username = (user.user_metadata or {}).get(
                    "username",
                    "Пользователь",
                )

                current_user = {
                    "id": user_id,
                    "username": username,
                }

                activate_user_database(user_id)

                save_visit(user_id)

                login_error = ""
                render()

            except Exception:
                login_error = "Неверный email или пароль"
                render()
            
        def open_register(e):
            nonlocal auth_screen_type

            auth_screen_type = "register"
            render()

        return ft.Container(
            content=ft.Column(
                [
                    ft.Text("UNHABIT", size=36, weight=ft.FontWeight.BOLD),
                    ft.Text("ВОЙТИ В АККАУНТ", size=20),
                    email_input,
                    password_input,
                    error_text,
                    ft.Button("ВОЙТИ", on_click=submit_login),
                    ft.TextButton(
                        "Нет аккаунта? Зарегистрироваться",
                        on_click=open_register,
                    ),
                ],
                horizontal_alignment=ft.CrossAxisAlignment.CENTER,
                alignment=ft.MainAxisAlignment.CENTER,
                spacing=20,
            ),
            padding=24,
            expand=True,
        )

    def register_screen():
        username_input = ft.TextField(
            label="ИМЯ",
            width=300,
        )

        email_input = ft.TextField(
            label="EMAIL",
            width=300,
        )

        password_input = ft.TextField(
            label="ПАРОЛЬ",
            password=True,
            can_reveal_password=True,
            width=300,
        )

        confirm_input = ft.TextField(
            label="ПОВТОРИ ПАРОЛЬ",
            password=True,
            can_reveal_password=True,
            width=300,
        )

        error_text = ft.Text(
            register_error,
            color="#FF5555",
        )

        def submit_register(e):
            nonlocal current_user, register_error

            username = username_input.value or ""
            email = email_input.value or ""
            password = password_input.value or ""
            confirm = confirm_input.value or ""

            if not username.strip() or not email.strip():
                register_error = "Заполни все поля"
            elif len(password) < 8:
                register_error = "Пароль должен содержать минимум 8 символов"
            elif password != confirm:
                register_error = "Пароли не совпадают"
            else:
                try:
                    response = supabase.auth.sign_up({
                        "email": email.strip(),
                        "password": password,
                        "options": {
                            "data": {
                                "username": username.strip(),
                            }
                        },
                    })

                    user = response.user
                    session = response.session

                    if user is None:
                        register_error = "Не удалось создать аккаунт"
                    elif session is None:
                        register_error = (
                            "Аккаунт создан! Подтверди email "
                            "по ссылке в письме, затем войди."
                        )
                    else:
                        user_id = str(user.id)

                        current_user = {
                            "id": user_id,
                            "username": username.strip(),
                        }

                        activate_user_database(user_id)

                        save_visit(user_id)

                        register_error = ""
                        render()
                        return

                except Exception as error:
                    print("SUPABASE REGISTER ERROR:", repr(error))
                    register_error = str(error)

            render()

        def open_login(e):
            nonlocal auth_screen_type, register_error

            auth_screen_type = "login"
            register_error = ""
            render()

        return ft.Container(
            content=ft.Column(
                [
                    ft.Text("UNHABIT", size=36, weight=ft.FontWeight.BOLD),
                    ft.Text("СОЗДАТЬ АККАУНТ", size=20),
                    username_input,
                    email_input,
                    password_input,
                    confirm_input,
                    error_text,
                    ft.Button(
                        "ЗАРЕГИСТРИРОВАТЬСЯ",
                        on_click=submit_register,
                    ),
                    ft.TextButton(
                        "Уже есть аккаунт? Войти",
                        on_click=open_login,
                    ),
                ],
                horizontal_alignment=ft.CrossAxisAlignment.CENTER,
                alignment=ft.MainAxisAlignment.CENTER,
                spacing=15,
            ),
            padding=24,
            expand=True,
        )

    def render():
        page.controls.clear()

        if current_user is None:
            if auth_screen_type == "register":
                content = register_screen()
            else:
                content = login_screen()

            page.add(
                ft.Container(
                    content=content,
                    padding=24,
                    expand=True,
                )
            )

        else:
            if not section_selected:
                content = ft.Container(
                    content=ft.Column(
                        [
                            ft.Container(expand=True),
                            ft.Text(
                                "UNHABIT.",
                                size=48,
                                weight=ft.FontWeight.BOLD,
                            ),
                            ft.Text(
                                "ДОБРО ПОЖАЛОВАТЬ",
                                size=16,
                                color="#888888",
                            ),
                            ft.Text(
                                "Выбери раздел, чтобы начать.",
                                size=13,
                                color="#666666",
                            ),
                            ft.Container(expand=True),
                        ],
                        horizontal_alignment=ft.CrossAxisAlignment.CENTER,
                        alignment=ft.MainAxisAlignment.CENTER,
                        spacing=18,
                    ),
                    expand=True,
                )

            elif game_active:
                content = memory_screen()
            elif focus_active:
                content = focus_screen()
            elif focus_finished:
                content = focus_result_screen()
            elif relax_active:
                content = relax_screen()
            else:
                content = screens[selected_index]()

            page.add(
                ft.Column(
                    [
                        ft.Container(
                            content=content,
                            padding=24,
                            expand=True,
                        ),
                        custom_navigation(),
                    ],
                    spacing=0,
                    expand=True,
                )
            )
        
    page.navigation_bar = None

    render()


if __name__ == "__main__":
    ft.run(main)
