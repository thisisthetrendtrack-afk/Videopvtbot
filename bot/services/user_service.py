from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from bot.models import Redemption, RedeemKey, UsageLog, User


@dataclass
class AccessState:
    allowed: bool
    reason: str
    has_trial: bool
    has_plan: bool


class UserService:
    def __init__(self, session: Session):
        self.session = session

    def get_or_create_user(self, telegram_user_id: int, username: str | None) -> tuple[User, bool]:
        user = self.session.scalar(select(User).where(User.user_id == telegram_user_id))
        if user:
            if username and user.username != username:
                user.username = username
                self.session.add(user)
                self.session.commit()
            return user, False

        user = User(
            user_id=telegram_user_id,
            username=username or "",
            trial_used=0,
            remaining_trials=2,
            plan_status="inactive",
            plan_expiry=None,
        )
        self.session.add(user)
        self.session.commit()
        self.session.refresh(user)
        return user, True

    def refresh_plan_status(self, user: User) -> User:
        now = datetime.utcnow()
        if user.plan_expiry and user.plan_expiry > now:
            user.plan_status = "active"
        else:
            user.plan_status = "inactive"
            user.plan_expiry = None
        self.session.add(user)
        self.session.commit()
        self.session.refresh(user)
        return user

    def get_access_state(self, user: User, is_image_tool: bool) -> AccessState:
        user = self.refresh_plan_status(user)
        has_plan = user.plan_status == "active"
        has_trial = user.remaining_trials > 0

        if has_plan or has_trial:
            return AccessState(allowed=True, reason="eligible", has_trial=has_trial, has_plan=has_plan)

        return AccessState(allowed=False, reason="trial-exhausted-no-plan", has_trial=False, has_plan=False)

    def consume_trial_if_needed(self, user: User, is_image_tool: bool) -> User:
        user = self.refresh_plan_status(user)
        if not is_image_tool:
            return user
        if user.plan_status == "active":
            return user
        if user.remaining_trials > 0:
            user.remaining_trials -= 1
            user.trial_used += 1
            self.session.add(user)
            self.session.commit()
            self.session.refresh(user)
        return user

    def activate_plan(self, user: User, duration_days: int, commit: bool = True) -> User:
        now = datetime.utcnow()
        base_time = user.plan_expiry if user.plan_expiry and user.plan_expiry > now else now
        user.plan_expiry = base_time + timedelta(days=duration_days)
        user.plan_status = "active"
        self.session.add(user)
        if commit:
            self.session.commit()
            self.session.refresh(user)
        return user

    def redeem_key(self, user: User, key_code: str) -> tuple[bool, str]:
        key_code = key_code.strip()
        key = self.session.scalar(select(RedeemKey).where(RedeemKey.key_code == key_code))
        if not key:
            return False, "Invalid key."
        if not key.is_active:
            return False, "This key is inactive."
        if key.expires_at and key.expires_at <= datetime.utcnow():
            return False, "This key has expired."
        if key.used_count >= key.usage_limit:
            return False, "This key usage limit has been reached."

        existing = self.session.scalar(
            select(Redemption).where(
                Redemption.user_id == user.id,
                Redemption.redeem_key_id == key.id,
            )
        )
        if existing:
            return False, "You have already redeemed this key."

        redemption = Redemption(user_id=user.id, redeem_key_id=key.id)
        key.used_count += 1
        parts = [k for k in (user.redeemed_keys or "").split(",") if k]
        if key_code not in parts:
            user.redeemed_keys = ",".join(parts + [key_code])
        self.session.add(redemption)
        self.session.add(key)
        self.session.add(user)

        self.activate_plan(user, key.duration_days, commit=False)
        self.session.commit()
        self.session.refresh(user)
        return True, f"Plan activated for {key.duration_days} day(s)."

    def create_redeem_key(
        self,
        key_code: str,
        duration_days: int,
        usage_limit: int,
        expires_at: Optional[datetime],
        admin_id: int,
    ) -> RedeemKey:
        key = RedeemKey(
            key_code=key_code,
            duration_days=duration_days,
            usage_limit=usage_limit,
            used_count=0,
            expires_at=expires_at,
            is_active=True,
            created_by_admin_id=admin_id,
        )
        self.session.add(key)
        self.session.commit()
        self.session.refresh(key)
        return key

    def user_summary(self) -> str:
        users = self.session.scalars(select(User).order_by(User.created_at.asc())).all()
        if not users:
            return "No users yet."

        lines = ["Users:"]
        for u in users:
            expiry = u.plan_expiry.isoformat() if u.plan_expiry else "-"
            redeemed = u.redeemed_keys or "-"
            lines.append(
                f"- id={u.user_id} username=@{u.username or '-'} trials={u.remaining_trials} "
                f"plan={u.plan_status} expiry={expiry} trial_used={u.trial_used} redeemed_keys={redeemed}"
            )
        return "\n".join(lines)

    def keys_summary(self) -> str:
        keys = self.session.scalars(select(RedeemKey).order_by(RedeemKey.created_at.desc())).all()
        if not keys:
            return "No keys generated yet."

        lines = ["Keys:"]
        for k in keys:
            expiry = k.expires_at.isoformat() if k.expires_at else "-"
            lines.append(
                f"- code={k.key_code} days={k.duration_days} used={k.used_count}/{k.usage_limit} "
                f"expires={expiry} active={k.is_active}"
            )
        return "\n".join(lines)

    def log_usage(
        self,
        user: User,
        tool_key: str,
        endpoint: str,
        status: str,
        response_id: str | None,
        details: str,
    ) -> None:
        self.session.add(
            UsageLog(
                user_id=user.id,
                tool_key=tool_key,
                endpoint=endpoint,
                status=status,
                response_id=response_id,
                details=details,
            )
        )
        self.session.commit()
