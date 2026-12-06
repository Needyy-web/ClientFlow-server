"""Localized transactional email templates.

Security emails (verification, password reset, email change) are always sent
and cannot be disabled. Assignment notifications are optional and are gated by
the recipient's ``notify_email`` preference before this module is called.
"""

from __future__ import annotations

from dataclasses import dataclass

from tokens import frontend_url

DEFAULT_LANGUAGE = "ru"


@dataclass(frozen=True)
class EmailContent:
    subject: str
    text: str


def normalize_language(value: str | None) -> str:
    return "en" if value == "en" else DEFAULT_LANGUAGE


def verification_email(token: str, language: str = DEFAULT_LANGUAGE) -> EmailContent:
    link = frontend_url(f"/verify-email/{token}")
    if normalize_language(language) == "en":
        return EmailContent(
            subject="Confirm your ClientFlow email",
            text=(
                "Hello!\n\n"
                "Confirm your email address to finish signing up for ClientFlow:\n"
                f"{link}\n\n"
                "The link is valid for 24 hours. If you did not sign up, "
                "ignore this email."
            ),
        )
    return EmailContent(
        subject="Подтверждение почты в ClientFlow",
        text=(
            "Здравствуйте!\n\n"
            "Подтвердите адрес почты, чтобы завершить регистрацию в ClientFlow:\n"
            f"{link}\n\n"
            "Ссылка действует 24 часа. Если вы не регистрировались, "
            "проигнорируйте письмо."
        ),
    )


def password_reset_email(token: str, language: str = DEFAULT_LANGUAGE) -> EmailContent:
    link = frontend_url(f"/reset-password/{token}")
    if normalize_language(language) == "en":
        return EmailContent(
            subject="Reset your ClientFlow password",
            text=(
                "Hello!\n\n"
                "A password reset was requested for your ClientFlow account:\n"
                f"{link}\n\n"
                "The link is valid for 1 hour and can be used once. If you did "
                "not request it, ignore this email; the password stays unchanged."
            ),
        )
    return EmailContent(
        subject="Сброс пароля в ClientFlow",
        text=(
            "Здравствуйте!\n\n"
            "Для вашего аккаунта ClientFlow запросили сброс пароля:\n"
            f"{link}\n\n"
            "Ссылка действует 1 час и срабатывает один раз. Если вы не "
            "запрашивали сброс, проигнорируйте письмо — пароль останется прежним."
        ),
    )


def email_change_email(
    token: str,
    new_email: str,
    language: str = DEFAULT_LANGUAGE,
) -> EmailContent:
    link = frontend_url(f"/confirm-email/{token}")
    if normalize_language(language) == "en":
        return EmailContent(
            subject="Confirm your new ClientFlow email",
            text=(
                "Hello!\n\n"
                f"Confirm the new email address {new_email} for your ClientFlow "
                "account:\n"
                f"{link}\n\n"
                "The link is valid for 24 hours. Until you confirm it, the old "
                "address stays active. If you did not request the change, "
                "ignore this email."
            ),
        )
    return EmailContent(
        subject="Подтверждение новой почты в ClientFlow",
        text=(
            "Здравствуйте!\n\n"
            f"Подтвердите новый адрес {new_email} для аккаунта ClientFlow:\n"
            f"{link}\n\n"
            "Ссылка действует 24 часа. До подтверждения остаётся активен "
            "прежний адрес. Если вы не запрашивали смену, проигнорируйте письмо."
        ),
    )


def invitation_email(
    token: str,
    organization_name: str,
    language: str = DEFAULT_LANGUAGE,
) -> EmailContent:
    link = frontend_url(f"/register/{token}")
    if normalize_language(language) == "en":
        return EmailContent(
            subject=f"Invitation to {organization_name} on ClientFlow",
            text=(
                "Hello!\n\n"
                f"You were invited to join {organization_name} on ClientFlow. "
                "Create an account to accept the invitation:\n"
                f"{link}\n\n"
                "The link is valid for 7 days and can be used once."
            ),
        )
    return EmailContent(
        subject=f"Приглашение в {organization_name} на ClientFlow",
        text=(
            "Здравствуйте!\n\n"
            f"Вас пригласили в организацию {organization_name} на ClientFlow. "
            "Создайте аккаунт, чтобы принять приглашение:\n"
            f"{link}\n\n"
            "Ссылка действует 7 дней и срабатывает один раз."
        ),
    )


def order_assigned_email(
    order_title: str,
    order_id: int,
    language: str = DEFAULT_LANGUAGE,
) -> EmailContent:
    link = frontend_url(f"/orders/{order_id}")
    if normalize_language(language) == "en":
        return EmailContent(
            subject="New order assigned to you in ClientFlow",
            text=(
                "Hello!\n\n"
                f'You were assigned the order "{order_title}":\n'
                f"{link}\n\n"
                "You can turn off assignment emails in the notification settings."
            ),
        )
    return EmailContent(
        subject="Вам назначен новый заказ в ClientFlow",
        text=(
            "Здравствуйте!\n\n"
            f"Вам назначен заказ «{order_title}»:\n"
            f"{link}\n\n"
            "Письма о назначении можно отключить в настройках уведомлений."
        ),
    )
