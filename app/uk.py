"""Ukrainian display labels for stable database and API identifiers."""

LABELS = {
    "Monthly": "Місячний тариф",
    "Annual": "Річний тариф",
    "active": "активна",
    "canceled": "скасована",
    "open": "відкрите",
    "paid": "сплачено",
    "completed": "завершено",
    "settled": "проведено",
    "web": "сайт",
    "app_store": "App Store",
    "google_play": "Google Play",
    "GENERAL_FAQ": "Довідка",
    "GENERAL_CHAT": "Вільна розмова",
    "SUBSCRIPTION_STATUS": "Статус підписки",
    "BILLING_HISTORY": "Історія платежів",
    "CANCEL_SUBSCRIPTION": "Скасування підписки",
    "REFUND_REQUEST": "Повернення коштів",
    "TECHNICAL_ISSUE": "Технічна проблема",
    "UNKNOWN": "Потребує уточнення",
    "Financial request requires human review; no refund was executed.": "Фінансове звернення потребує перевірки оператором.",
    "Customer requested human help or standard guidance was insufficient.": "Клієнту потрібна допомога оператора.",
}


def label(value: str) -> str:
    return LABELS.get(value, value)


def money(amount_cents: int, currency: str) -> str:
    amount = f"{abs(amount_cents) // 100:,}".replace(",", " ")
    return f"{'-' if amount_cents < 0 else ''}{amount},{abs(amount_cents) % 100:02d} {currency}"
