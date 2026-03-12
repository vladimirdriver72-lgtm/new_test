from __future__ import annotations

import logging
from dataclasses import dataclass
from enum import Enum
from os import getenv

from dotenv import load_dotenv
from telegram import Update
from telegram.ext import Application, CommandHandler, ContextTypes


class Role(str, Enum):
    SUPERUSER = "superuser"
    ADMIN = "admin"
    USER = "user"


@dataclass
class Profile:
    user_id: int
    role: Role = Role.USER
    loyalty_points: int = 0


class BotState:
    def __init__(self, superusers: set[int]) -> None:
        self.profiles: dict[int, Profile] = {}
        self.menu: list[tuple[str, int]] = [
            ("Эспрессо", 180),
            ("Капучино", 240),
            ("Латте", 260),
            ("Круассан", 170),
        ]
        self.superusers = superusers
        self.admin_ids: set[int] = set()

    def ensure_profile(self, user_id: int) -> Profile:
        profile = self.profiles.get(user_id)
        if profile:
            return profile

        role = Role.SUPERUSER if user_id in self.superusers else Role.USER
        profile = Profile(user_id=user_id, role=role)
        self.profiles[user_id] = profile
        return profile

    def role_of(self, user_id: int) -> Role:
        if user_id in self.superusers:
            return Role.SUPERUSER
        if user_id in self.admin_ids:
            return Role.ADMIN
        return Role.USER


STATE: BotState | None = None


def require_role(min_role: Role):
    order = {Role.USER: 1, Role.ADMIN: 2, Role.SUPERUSER: 3}

    def decorator(fn):
        async def wrapped(update: Update, context: ContextTypes.DEFAULT_TYPE):
            assert STATE is not None
            user = update.effective_user
            if user is None:
                return

            role = STATE.role_of(user.id)
            if order[role] < order[min_role]:
                await update.effective_message.reply_text(
                    "Недостаточно прав для этой команды."
                )
                return
            return await fn(update, context)

        return wrapped

    return decorator


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    assert STATE is not None
    user = update.effective_user
    if user is None:
        return

    profile = STATE.ensure_profile(user.id)
    text = (
        "☕ Добро пожаловать в кофейню!\n\n"
        "Команды:\n"
        "/menu — меню\n"
        "/order <номер> — оформить заказ\n"
        "/points — мои баллы\n"
        "/promo — персональная акция\n"
        "/referral — пригласить друга\n\n"
        f"Ваш уровень доступа: {profile.role.value}"
    )
    await update.effective_message.reply_text(text)


async def menu(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    assert STATE is not None
    lines = ["Меню:"]
    for idx, (name, price) in enumerate(STATE.menu, start=1):
        lines.append(f"{idx}. {name} — {price} ₽")
    await update.effective_message.reply_text("\n".join(lines))


async def order(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    assert STATE is not None
    user = update.effective_user
    if user is None:
        return

    profile = STATE.ensure_profile(user.id)
    if not context.args:
        await update.effective_message.reply_text("Пример: /order 2")
        return

    try:
        item_index = int(context.args[0]) - 1
        item_name, price = STATE.menu[item_index]
    except (ValueError, IndexError):
        await update.effective_message.reply_text("Некорректный номер позиции.")
        return

    earned = max(1, price // 20)
    profile.loyalty_points += earned

    upsell = "Добавить сироп за 40 ₽? Ответьте в чате: 'сироп'."
    await update.effective_message.reply_text(
        f"Заказ принят: {item_name} за {price} ₽. Начислено {earned} баллов.\n{upsell}"
    )


async def points(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    assert STATE is not None
    user = update.effective_user
    if user is None:
        return

    profile = STATE.ensure_profile(user.id)
    await update.effective_message.reply_text(
        f"У вас {profile.loyalty_points} баллов."
    )


async def promo(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    assert STATE is not None
    user = update.effective_user
    if user is None:
        return

    profile = STATE.ensure_profile(user.id)
    if profile.loyalty_points >= 50:
        msg = "🔥 VIP-предложение: -20% на второй напиток сегодня."
    else:
        msg = "🎁 Добро пожаловать: возьмите десерт со скидкой 15% по коду SWEET15."
    await update.effective_message.reply_text(msg)


async def referral(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    user = update.effective_user
    if user is None:
        return
    code = f"COFFEE-{user.id}"
    await update.effective_message.reply_text(
        f"Ваша реферальная ссылка:\nhttps://t.me/your_coffee_bot?start={code}\n"
        "За каждого друга — 30 баллов."
    )


@require_role(Role.SUPERUSER)
async def add_admin(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    assert STATE is not None
    if not context.args:
        await update.effective_message.reply_text("Пример: /add_admin 123456789")
        return

    try:
        admin_id = int(context.args[0])
    except ValueError:
        await update.effective_message.reply_text("ID администратора должен быть числом.")
        return

    STATE.admin_ids.add(admin_id)
    await update.effective_message.reply_text(f"Пользователь {admin_id} назначен администратором.")


@require_role(Role.ADMIN)
async def add_item(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    assert STATE is not None
    if len(context.args) < 2:
        await update.effective_message.reply_text("Пример: /add_item Раф 320")
        return

    *name_parts, price_str = context.args
    try:
        price = int(price_str)
    except ValueError:
        await update.effective_message.reply_text("Цена должна быть числом.")
        return

    name = " ".join(name_parts)
    STATE.menu.append((name, price))
    await update.effective_message.reply_text(f"Добавлено: {name} — {price} ₽")


@require_role(Role.ADMIN)
async def report(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    assert STATE is not None
    total_users = len(STATE.profiles)
    active_admins = len(STATE.admin_ids)
    total_points = sum(p.loyalty_points for p in STATE.profiles.values())

    await update.effective_message.reply_text(
        "📊 Быстрый отчёт:\n"
        f"Пользователей: {total_users}\n"
        f"Администраторов: {active_admins}\n"
        f"Начислено баллов: {total_points}"
    )


def build_application() -> Application:
    load_dotenv()
    token = getenv("BOT_TOKEN")
    if not token:
        raise RuntimeError("BOT_TOKEN not set")

    raw_superusers = getenv("SUPERUSER_IDS", "")
    superusers = {
        int(x.strip())
        for x in raw_superusers.split(",")
        if x.strip().isdigit()
    }

    global STATE
    STATE = BotState(superusers=superusers)

    application = Application.builder().token(token).build()
    application.add_handler(CommandHandler("start", start))
    application.add_handler(CommandHandler("menu", menu))
    application.add_handler(CommandHandler("order", order))
    application.add_handler(CommandHandler("points", points))
    application.add_handler(CommandHandler("promo", promo))
    application.add_handler(CommandHandler("referral", referral))

    application.add_handler(CommandHandler("add_admin", add_admin))
    application.add_handler(CommandHandler("add_item", add_item))
    application.add_handler(CommandHandler("report", report))
    return application


def main() -> None:
    logging.basicConfig(
        format="%(asctime)s - %(name)s - %(levelname)s - %(message)s", level=logging.INFO
    )
    app = build_application()
    app.run_polling()


if __name__ == "__main__":
    main()
