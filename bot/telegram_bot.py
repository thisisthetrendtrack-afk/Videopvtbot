from __future__ import annotations

import asyncio
import json
import logging
import secrets
import string
from datetime import datetime
from typing import Any

from sqlalchemy import func, select
from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.ext import (
    Application,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

from bot.config import Settings
from bot import database
from bot.models import User, UsageLog
from bot.services.modelslab_client import ModelsLabClient, ModelsLabError
from bot.services.rate_limiter import RateLimiter
from bot.services.user_service import UserService
from bot.tool_catalog import TOOL_MAP, TOOLS, ToolField

logger = logging.getLogger(__name__)

PENDING_TOOL_STATE = "pending_tool_state"
AWAITING_REDEEM_STATE = "awaiting_redeem_key"


class BotContext:
    def __init__(self, settings: Settings, modelslab_client: ModelsLabClient, rate_limiter: RateLimiter):
        self.settings = settings
        self.modelslab_client = modelslab_client
        self.rate_limiter = rate_limiter


def _ctx(application: Application) -> BotContext:
    return application.bot_data["ctx"]


def _is_admin(telegram_user_id: int, username: str | None, settings: Settings) -> bool:
    if telegram_user_id != settings.admin_id:
        return False
    if not username:
        return False
    if username.lower() != settings.admin_username:
        return False
    return True


def _chunk(items: list[Any], size: int) -> list[list[Any]]:
    return [items[i : i + size] for i in range(0, len(items), size)]


def _tool_grid_keyboard() -> InlineKeyboardMarkup:
    buttons = [InlineKeyboardButton(tool.label, callback_data=f"tool:{tool.key}") for tool in TOOLS]
    rows = _chunk(buttons, 3)
    return InlineKeyboardMarkup(rows)


def _paywall_keyboard(settings: Settings) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        [
            [InlineKeyboardButton("Buy Plan", url=settings.buy_plan_url)],
            [InlineKeyboardButton("Redeem Key", callback_data="redeem:start")],
        ]
    )


def _status_text(user: User) -> str:
    expiry = user.plan_expiry.strftime("%Y-%m-%d %H:%M UTC") if user.plan_expiry else "-"
    return (
        f"Plan: {user.plan_status}\n"
        f"Plan expiry: {expiry}\n"
        f"Remaining free image trials: {user.remaining_trials}\n"
        f"Trial used: {user.trial_used}"
    )


async def _send_long_message(update: Update, text: str) -> None:
    chat = update.effective_chat
    if not chat:
        return
    chunk_size = 3800
    for i in range(0, len(text), chunk_size):
        await chat.send_message(text=text[i : i + chunk_size])


def _parse_field_value(field: ToolField, raw_value: str) -> Any:
    value = raw_value.strip()
    if not value and not field.optional:
        raise ValueError(f"{field.name} cannot be empty.")
    if not value and field.optional:
        return None

    if field.field_type == "str":
        return value
    if field.field_type == "int":
        return int(value)
    if field.field_type == "float":
        return float(value)
    if field.field_type == "bool":
        lowered = value.lower()
        if lowered in {"true", "yes", "1"}:
            return True
        if lowered in {"false", "no", "0"}:
            return False
        raise ValueError("Use true/false, yes/no, or 1/0.")
    if field.field_type == "url_list":
        return [v.strip() for v in value.split(",") if v.strip()]
    if field.field_type == "json":
        return json.loads(value)

    return value


def _media_kind_from_url(url: str) -> str:
    lowered = url.lower()
    if any(lowered.endswith(ext) for ext in [".png", ".jpg", ".jpeg", ".webp", ".gif"]):
        return "image"
    if any(lowered.endswith(ext) for ext in [".mp4", ".webm", ".mov", ".avi"]):
        return "video"
    if any(lowered.endswith(ext) for ext in [".mp3", ".wav", ".ogg", ".m4a", ".flac"]):
        return "audio"
    return "url"


async def _send_tool_outputs(update: Update, payload: dict[str, Any]) -> None:
    chat = update.effective_chat
    if not chat:
        return

    output = payload.get("output")
    if isinstance(output, list) and output:
        for item in output[:8]:
            if isinstance(item, str):
                kind = _media_kind_from_url(item)
                if kind == "image":
                    await chat.send_photo(photo=item)
                elif kind == "video":
                    await chat.send_video(video=item)
                elif kind == "audio":
                    await chat.send_audio(audio=item)
                else:
                    await chat.send_message(item)
            else:
                await chat.send_message(text=json.dumps(item, indent=2)[:3800])
    else:
        await _send_long_message(update, json.dumps(payload, indent=2)[:3800])


async def _show_access_or_tools(update: Update, context: ContextTypes.DEFAULT_TYPE, user: User) -> None:
    app_ctx = _ctx(context.application)
    with database.SessionLocal() as session:
        svc = UserService(session)
        refreshed = session.scalar(select(User).where(User.user_id == user.user_id))
        if refreshed is not None:
            user = svc.refresh_plan_status(refreshed)

    if user.plan_status == "active" or user.remaining_trials > 0:
        text = f"Access granted. Select a tool:\n\n{_status_text(user)}"
        await update.effective_chat.send_message(text=text, reply_markup=_tool_grid_keyboard())
        return

    await update.effective_chat.send_message(
        text=(
            "Your free trials are exhausted and no active plan was found.\n"
            "Please buy a plan or redeem a key to continue."
        ),
        reply_markup=_paywall_keyboard(app_ctx.settings),
    )


async def start_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.effective_user or not update.effective_chat:
        return

    with database.SessionLocal() as session:
        svc = UserService(session)
        user, is_new = svc.get_or_create_user(update.effective_user.id, update.effective_user.username)
        user = svc.refresh_plan_status(user)

        if is_new:
            await update.effective_chat.send_message("You have 2 free image generations.")

        await _show_access_or_tools(update, context, user)


async def redeem_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    app_ctx = _ctx(context.application)
    if not update.effective_user or not update.effective_chat:
        return

    with database.SessionLocal() as session:
        svc = UserService(session)
        user, _ = svc.get_or_create_user(update.effective_user.id, update.effective_user.username)

        key_code = " ".join(context.args).strip()
        if not key_code:
            context.user_data[AWAITING_REDEEM_STATE] = True
            await update.effective_chat.send_message("Send your redeem key now.")
            return

        ok, msg = svc.redeem_key(user, key_code)
        if ok:
            await update.effective_chat.send_message(msg)
            await _show_access_or_tools(update, context, user)
        else:
            await update.effective_chat.send_message(msg, reply_markup=_paywall_keyboard(app_ctx.settings))


async def tool_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    app_ctx = _ctx(context.application)
    query = update.callback_query
    if not query or not query.from_user or not update.effective_chat:
        return

    await query.answer()

    data = query.data or ""
    if data == "redeem:start":
        context.user_data[AWAITING_REDEEM_STATE] = True
        await update.effective_chat.send_message("Send your redeem key now.")
        return

    if not data.startswith("tool:"):
        return

    tool_key = data.split(":", 1)[1]
    tool = TOOL_MAP.get(tool_key)
    if not tool:
        await update.effective_chat.send_message("Unknown tool.")
        return

    if not app_ctx.rate_limiter.allow(query.from_user.id):
        await update.effective_chat.send_message("Rate limit reached. Please wait and try again.")
        return

    with database.SessionLocal() as session:
        svc = UserService(session)
        user, _ = svc.get_or_create_user(query.from_user.id, query.from_user.username)
        access = svc.get_access_state(user, tool.is_image_tool)

        if not access.allowed:
            await update.effective_chat.send_message(
                text=(
                    "You have no free trials remaining and no active plan.\n"
                    "Please buy a plan or redeem a key."
                ),
                reply_markup=_paywall_keyboard(app_ctx.settings),
            )
            return

    context.user_data[PENDING_TOOL_STATE] = {
        "tool_key": tool.key,
        "index": 0,
        "payload": {},
    }

    if not tool.fields:
        await _execute_pending_tool(update, context)
        return

    first_field = tool.fields[0]
    await update.effective_chat.send_message(
        text=f"{tool.label} selected.\n{first_field.prompt}",
    )


async def _execute_pending_tool(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    app_ctx = _ctx(context.application)
    if not update.effective_user or not update.effective_chat:
        return

    state = context.user_data.get(PENDING_TOOL_STATE)
    if not state:
        return

    tool = TOOL_MAP.get(state["tool_key"])
    if not tool:
        context.user_data.pop(PENDING_TOOL_STATE, None)
        await update.effective_chat.send_message("Tool no longer available.")
        return

    payload = dict(tool.defaults or {})
    payload.update(state["payload"])

    processing_msg = await update.effective_chat.send_message("Processing...")

    with database.SessionLocal() as session:
        svc = UserService(session)
        user, _ = svc.get_or_create_user(update.effective_user.id, update.effective_user.username)

        access = svc.get_access_state(user, tool.is_image_tool)
        if not access.allowed:
            context.user_data.pop(PENDING_TOOL_STATE, None)
            await processing_msg.delete()
            await update.effective_chat.send_message(
                text="You are blocked. Buy plan or redeem key.",
                reply_markup=_paywall_keyboard(app_ctx.settings),
            )
            return

        try:
            result = await asyncio.to_thread(
                app_ctx.modelslab_client.call_tool,
                tool.endpoint,
                payload,
                tool.fetch_kind,
            )
            user = svc.consume_trial_if_needed(user, tool.is_image_tool)
            svc.log_usage(
                user=user,
                tool_key=tool.key,
                endpoint=tool.endpoint,
                status="success",
                response_id=str(result.payload.get("id")) if result.payload.get("id") else None,
                details=f"status={result.status}",
            )

            await processing_msg.edit_text("Completed.")
            await _send_tool_outputs(update, result.payload)
            await update.effective_chat.send_message(_status_text(user))
            await _show_access_or_tools(update, context, user)
        except ModelsLabError as err:
            svc.log_usage(
                user=user,
                tool_key=tool.key,
                endpoint=tool.endpoint,
                status="error",
                response_id=None,
                details=str(err),
            )
            await processing_msg.edit_text(f"Failed: {err}")
        except Exception as err:  # noqa: BLE001
            logger.exception("Tool execution failed")
            svc.log_usage(
                user=user,
                tool_key=tool.key,
                endpoint=tool.endpoint,
                status="error",
                response_id=None,
                details=f"unexpected:{err}",
            )
            await processing_msg.edit_text("Unexpected error while processing your request.")
        finally:
            context.user_data.pop(PENDING_TOOL_STATE, None)


async def text_router(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    app_ctx = _ctx(context.application)
    if not update.effective_user or not update.effective_chat or not update.message:
        return

    text = (update.message.text or "").strip()
    if not text:
        return

    if context.user_data.get(AWAITING_REDEEM_STATE):
        with database.SessionLocal() as session:
            svc = UserService(session)
            user, _ = svc.get_or_create_user(update.effective_user.id, update.effective_user.username)
            ok, msg = svc.redeem_key(user, text)
            context.user_data.pop(AWAITING_REDEEM_STATE, None)

            if ok:
                await update.effective_chat.send_message(msg)
                await _show_access_or_tools(update, context, user)
            else:
                await update.effective_chat.send_message(msg, reply_markup=_paywall_keyboard(app_ctx.settings))
        return

    state = context.user_data.get(PENDING_TOOL_STATE)
    if not state:
        await update.effective_chat.send_message(
            "Use /start and click a tool button to begin."
        )
        return

    tool = TOOL_MAP.get(state["tool_key"])
    if not tool:
        context.user_data.pop(PENDING_TOOL_STATE, None)
        await update.effective_chat.send_message("Tool not found. Please select again.")
        return

    field_index = state["index"]
    if field_index >= len(tool.fields):
        await _execute_pending_tool(update, context)
        return

    field = tool.fields[field_index]
    try:
        parsed = _parse_field_value(field, text)
    except Exception as err:  # noqa: BLE001
        await update.effective_chat.send_message(f"Invalid value: {err}\n{field.prompt}")
        return

    if parsed is not None:
        state["payload"][field.name] = parsed
    state["index"] = field_index + 1
    context.user_data[PENDING_TOOL_STATE] = state

    if state["index"] < len(tool.fields):
        next_field = tool.fields[state["index"]]
        await update.effective_chat.send_message(next_field.prompt)
        return

    await _execute_pending_tool(update, context)


def _generate_key_code() -> str:
    alphabet = string.ascii_uppercase + string.digits
    return "MLB-" + "".join(secrets.choice(alphabet) for _ in range(16))


async def admin_genkey(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    app_ctx = _ctx(context.application)
    if not update.effective_user or not update.effective_chat:
        return

    if not _is_admin(update.effective_user.id, update.effective_user.username, app_ctx.settings):
        await update.effective_chat.send_message("Unauthorized.")
        return

    if len(context.args) < 2:
        await update.effective_chat.send_message(
            "Usage: /genkey <duration_days> <usage_limit> [expiry_yyyy-mm-dd|none]"
        )
        return

    try:
        duration_days = int(context.args[0])
        usage_limit = int(context.args[1])
        expires_at = None
        if len(context.args) >= 3 and context.args[2].lower() != "none":
            expires_at = datetime.strptime(context.args[2], "%Y-%m-%d")
    except Exception:
        await update.effective_chat.send_message("Invalid args. Example: /genkey 30 100 2026-12-31")
        return

    if duration_days <= 0 or usage_limit <= 0:
        await update.effective_chat.send_message("duration_days and usage_limit must be > 0")
        return

    with database.SessionLocal() as session:
        svc = UserService(session)

        for _ in range(5):
            key_code = _generate_key_code()
            try:
                key = svc.create_redeem_key(
                    key_code=key_code,
                    duration_days=duration_days,
                    usage_limit=usage_limit,
                    expires_at=expires_at,
                    admin_id=app_ctx.settings.admin_id,
                )
                await update.effective_chat.send_message(
                    "Key created:\n"
                    f"code: {key.key_code}\n"
                    f"duration_days: {key.duration_days}\n"
                    f"usage_limit: {key.usage_limit}\n"
                    f"expires_at: {key.expires_at or '-'}"
                )
                return
            except Exception:
                continue

    await update.effective_chat.send_message("Failed to generate unique key. Try again.")


async def admin_users(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    app_ctx = _ctx(context.application)
    if not update.effective_user or not update.effective_chat:
        return
    if not _is_admin(update.effective_user.id, update.effective_user.username, app_ctx.settings):
        await update.effective_chat.send_message("Unauthorized.")
        return

    with database.SessionLocal() as session:
        svc = UserService(session)
        await _send_long_message(update, svc.user_summary())


async def admin_keys(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    app_ctx = _ctx(context.application)
    if not update.effective_user or not update.effective_chat:
        return
    if not _is_admin(update.effective_user.id, update.effective_user.username, app_ctx.settings):
        await update.effective_chat.send_message("Unauthorized.")
        return

    with database.SessionLocal() as session:
        svc = UserService(session)
        await _send_long_message(update, svc.keys_summary())


async def admin_grant(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    app_ctx = _ctx(context.application)
    if not update.effective_user or not update.effective_chat:
        return
    if not _is_admin(update.effective_user.id, update.effective_user.username, app_ctx.settings):
        await update.effective_chat.send_message("Unauthorized.")
        return

    if len(context.args) < 2:
        await update.effective_chat.send_message("Usage: /grant <telegram_user_id> <duration_days>")
        return

    try:
        target_user_id = int(context.args[0])
        duration_days = int(context.args[1])
    except Exception:
        await update.effective_chat.send_message("Invalid arguments.")
        return

    with database.SessionLocal() as session:
        svc = UserService(session)
        target = session.scalar(select(User).where(User.user_id == target_user_id))
        if not target:
            await update.effective_chat.send_message("User not found.")
            return

        svc.activate_plan(target, duration_days)
        await update.effective_chat.send_message(
            f"Plan granted: user_id={target_user_id}, duration_days={duration_days}."
        )


async def admin_usage(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    app_ctx = _ctx(context.application)
    if not update.effective_user or not update.effective_chat:
        return
    if not _is_admin(update.effective_user.id, update.effective_user.username, app_ctx.settings):
        await update.effective_chat.send_message("Unauthorized.")
        return

    with database.SessionLocal() as session:
        rows = session.execute(
            select(UsageLog.tool_key, func.count(UsageLog.id)).group_by(UsageLog.tool_key).order_by(func.count(UsageLog.id).desc())
        ).all()
        if not rows:
            await update.effective_chat.send_message("No usage logs yet.")
            return
        lines = ["Tool usage counts:"] + [f"- {tool}: {count}" for tool, count in rows]
        await _send_long_message(update, "\n".join(lines))


async def admin_help(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    app_ctx = _ctx(context.application)
    if not update.effective_user or not update.effective_chat:
        return
    if not _is_admin(update.effective_user.id, update.effective_user.username, app_ctx.settings):
        await update.effective_chat.send_message("Unauthorized.")
        return

    await update.effective_chat.send_message(
        "Admin commands:\n"
        "/genkey <duration_days> <usage_limit> [expiry_yyyy-mm-dd|none]\n"
        "/grant <telegram_user_id> <duration_days>\n"
        "/users\n"
        "/keys\n"
        "/usage"
    )


async def error_handler(update: object, context: ContextTypes.DEFAULT_TYPE) -> None:
    logger.exception("Telegram handler error", exc_info=context.error)


def register_handlers(application: Application) -> None:
    application.add_handler(CommandHandler("start", start_command))
    application.add_handler(CommandHandler("redeem", redeem_command))

    application.add_handler(CommandHandler("genkey", admin_genkey))
    application.add_handler(CommandHandler("users", admin_users))
    application.add_handler(CommandHandler("keys", admin_keys))
    application.add_handler(CommandHandler("grant", admin_grant))
    application.add_handler(CommandHandler("usage", admin_usage))
    application.add_handler(CommandHandler("admin", admin_help))

    application.add_handler(CallbackQueryHandler(tool_callback))
    application.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, text_router))

    application.add_error_handler(error_handler)


def build_application(settings: Settings, modelslab_client: ModelsLabClient, rate_limiter: RateLimiter) -> Application:
    application = Application.builder().token(settings.telegram_bot_token).build()
    application.bot_data["ctx"] = BotContext(
        settings=settings,
        modelslab_client=modelslab_client,
        rate_limiter=rate_limiter,
    )
    register_handlers(application)
    return application
