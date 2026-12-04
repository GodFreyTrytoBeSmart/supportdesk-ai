"""Explicit workflow: classification suggests; deterministic code authorizes and acts."""

import re

from app.auth import AuthContext
from app.db import Database
from app.intelligence import ClassificationResult, Intelligence, ModelFailure
from app.knowledge import KnowledgeBase
from app.models import AUTH_INTENTS, ChatRequest, ChatResponse, Classification, DebugInfo, Intent, Source
from app.tools import SupportTools, chat_fingerprint, record_response
from app.uk import label, money


def requests_human(message: str) -> bool:
    text = message.casefold().replace("’", "'")
    # A policy question can mention an operator without asking for a handoff.
    for clause in re.split(r"[.!?;,]|\b(?:but|and|але|і|й|та)\b", text):
        if re.search(
            r"\b(?:no need|don't (?:need|want)|do not (?:need|want))\b|не (?:потріб|хочу|передавай|з'єднуй)",
            clause,
        ):
            continue
        if re.fullmatch(
            r"\s*(?:(?:a )?human(?: help| support)?|support agent|оператор[ау]?)(?: please)?\s*", clause
        ):
            return True
        if re.search(
            r"(?:speak|talk|connect|transfer|escalate|need|want|would like|i'd like|give me|request|contact|ask|reach)"
            r"\b.{0,32}\b(?:human|(?:support )?agent|real person)\b"
            r"|(?:can|could) (?:a |an )?(?:human|support agent) (?:help|assist) me\b"
            r"|(?:потріб\w*|хочу|поклич\w*|переда\w*|перед[ау]й\w*|з['’]єдна\w*|зв['’]яж\w*|поговорити|поспілкуватися)"
            r".{0,32}\bоператор\w*"
            r"|still (?:not working|broken)|already tried|unresolved|can(?:not|'t) cancel"
            r"|cancellation failed|no cancel button|не (?:можу|вдалося) скасувати",
            clause,
        ):
            return True
    return False


class SupportService:
    def __init__(self, db: Database, intelligence: Intelligence):
        self.db = db
        self.intelligence = intelligence
        self.knowledge = KnowledgeBase()
        self.uk_knowledge = KnowledgeBase(language="uk")

    def handle(self, request: ChatRequest, context: AuthContext) -> ChatResponse:
        uk = bool(re.search(r"[а-яіїєґ]", request.message, re.I))
        knowledge = self.uk_knowledge if uk else self.knowledge
        tools = SupportTools(self.db, context)
        prior = tools.get_chat_ticket(request) if context.user_id else None
        result = (
            ClassificationResult(
                Classification(intent=prior.category, confidence=0, requires_authentication=True),
                "stored_ticket",
            )
            if prior
            else self.intelligence.classify(request.message)
        )
        intent = result.classification.intent
        needs_human = bool(prior) or request.request_human or requests_human(request.message)
        requires_auth = intent in AUTH_INTENTS or needs_human
        data, articles, ticket = {}, [], None
        case_status = "answered"
        selected_tool, routing = "none", "clarify"
        fallback = result.fallback_reason
        execution = "ok"
        answer_model = None

        if requires_auth and not context.user_id:
            case_status = "needs_authentication"
            routing = "authentication_required"
            message = "Please select a demo customer before I access private records or create a support ticket. Public help articles are available in Guest mode."
            if uk:
                message = "Оберіть демоакаунт у бічній панелі, щоб переглянути власні дані або передати звернення оператору."
        elif intent == Intent.REFUND_REQUEST or needs_human:
            selected_tool, routing = "create_support_ticket", "human_review"
            matches = set(re.findall(r"\btx_[a-z0-9_]{1,60}\b", request.message))
            transaction_id = request.transaction_id or (next(iter(matches)) if len(matches) == 1 else None)
            ticket, duplicate = (
                (prior, True)
                if prior
                else tools.create_support_ticket(
                    intent,
                    request.message,
                    transaction_id,
                    event_id=request.event_id,
                    submission_fingerprint=chat_fingerprint(request),
                )
            )
            intent = ticket.category  # A concurrent request may already have committed this event.
            case_status = "escalated"
            data = {"deduplicated": duplicate}
            execution = "duplicate_reused" if duplicate else "ticket_created"
            message = (
                f"{'Existing' if duplicate else 'New'} support ticket {ticket.id} is open for human review. "
                "No refund, cancellation, or other financial change has been performed. "
                + (
                    "The transaction was verified against your account."
                    if ticket.transaction_id
                    else "No transaction is linked. A reviewer can request more details; do not send card details or passwords."
                )
            )
            if uk:
                message = (
                    f"Звернення {ticket.id} вже в черзі."
                    if duplicate
                    else f"Звернення {ticket.id} передано оператору."
                )
                message += " " + (
                    "Операцію звірено з вашим акаунтом."
                    if ticket.transaction_id
                    else "Платіж до звернення не прив’язано."
                )
                message += " Кошти та підписка без змін."
        elif intent == Intent.SUBSCRIPTION_STATUS:
            selected_tool, routing = "get_my_subscription", "authenticated_account_lookup"
            subscription = tools.get_my_subscription()
            data = {"subscription": subscription}
            if subscription:
                message = (
                    f"Your synthetic {subscription['plan']} subscription is {subscription['status']}. "
                    f"Purchase channel: {subscription['channel']}. "
                    + (
                        f"Recorded renewal date: {subscription['renewal_date']}."
                        if subscription["renewal_date"]
                        else "There is no scheduled renewal in this demo record."
                    )
                )
            else:
                message = "No subscription is recorded for your account. You can request human help if this looks incorrect."
            if uk:
                if subscription:
                    status = label(subscription["status"])
                    message = f"Ваша підписка {status}. Канал покупки: {label(subscription['channel'])}."
                    if subscription["renewal_date"]:
                        message += f" Дата продовження: {subscription['renewal_date']}."
                else:
                    message = "Для цього акаунта підписку не знайдено."
        elif intent == Intent.BILLING_HISTORY:
            selected_tool, routing = "get_my_transactions", "authenticated_account_lookup"
            transactions = tools.get_my_transactions()
            data = {"transactions": transactions}
            lines = [
                f"{row['id']}: {row['currency']} {row['amount_cents'] // 100}.{row['amount_cents'] % 100:02d} · {row['status']} · {row['created_at'][:10]}"
                for row in transactions
            ]
            message = (
                "Your synthetic billing history:\n\n" + "\n\n".join(lines)
                if lines
                else "There are no transactions recorded for your account."
            )
            if uk:
                lines = [
                    f"{r['id']} · {money(r['amount_cents'], r['currency'])} · {label(r['status'])} · {r['created_at'][:10]}"
                    for r in transactions
                ]
                message = (
                    "Ваші платежі:\n\n" + "\n\n".join(lines)
                    if lines
                    else "У цьому акаунті ще немає платежів."
                )
        elif intent == Intent.CANCEL_SUBSCRIPTION:
            routing = "cancellation_guidance"
            selected_tool = "get_help_articles"
            subscription = tools.get_my_subscription() if context.user_id else None
            article = knowledge.get(f"cancel_{subscription['channel']}") if subscription else None
            if context.user_id and (not subscription or not article):
                requires_auth = True
                ticket, duplicate = tools.create_support_ticket(
                    intent,
                    request.message,
                    event_id=request.event_id,
                    submission_fingerprint=chat_fingerprint(request),
                )
                intent = ticket.category
                case_status, routing = "escalated", "missing_channel_human_review"
                selected_tool = "get_my_subscription + create_support_ticket"
                data = {"deduplicated": duplicate}
                execution = "duplicate_reused" if duplicate else "ticket_created"
                message = (
                    f"I could not verify cancellation instructions for your purchase channel. Support ticket {ticket.id} "
                    "is open for human review. No cancellation or financial change has been performed."
                )
            elif subscription:
                selected_tool = "get_my_subscription + get_help_articles"
                articles = [article] if article else []
                message = (
                    f"Your recorded purchase channel is {subscription['channel']}. "
                    + (
                        article.content
                        if article
                        else "Channel instructions are unavailable. Request human help to continue."
                    )
                    + " No cancellation has been executed by this assistant."
                )
                if subscription["status"] == "canceled":
                    message = "Your demo subscription is already marked canceled. " + message
            else:
                articles = [
                    knowledge.get(article_id)
                    for article_id in ("cancel_web", "cancel_app_store", "cancel_google_play")
                ]
                articles = [article for article in articles if article]
                message = (
                    "Cancellation depends on where you purchased. Select a demo customer for the recorded channel, "
                    "or use the matching instructions below. If you cannot identify the channel or these steps fail, request human help.\n\n"
                    + "\n\n".join(f"{article.title}: {article.content}" for article in articles)
                )
            if uk:
                if ticket:
                    message = f"Канал покупки не підтверджено. Звернення {ticket.id} передано оператору."
                elif subscription and subscription["status"] == "canceled":
                    message = (
                        f"Підписку вже скасовано. Канал покупки: {label(subscription['channel'])}. "
                        "Повторно скасовувати її не потрібно."
                    )
                else:
                    message = "\n\n".join(f"{article.title}: {article.content}" for article in articles)
        elif intent == Intent.GENERAL_CHAT:
            selected_tool, routing = "generate_chat_reply", "general_chat"
            try:
                if fallback in {
                    "model_timeout",
                    "model_unavailable",
                    "model_rate_limited",
                    "model_server_error",
                    "model_transport_configuration",
                    "model_http_error",
                }:
                    raise ModelFailure(fallback)
                message = self.intelligence.chat_reply(request.message, request.chat_history, uk)
                execution = "model_generated"
                answer_model = self.intelligence.settings.llm_model
            except ModelFailure as exc:
                execution = case_status = "model_unavailable"
                fallback = str(exc)
                message = (
                    "Зараз вільна розмова з моделлю недоступна. Ви можете переглянути довідку або перевірити підписку."
                    if uk
                    else "General chat with the model is currently unavailable. You can still use the help center or check your subscription."
                )
        elif intent in {Intent.GENERAL_FAQ, Intent.TECHNICAL_ISSUE}:
            selected_tool, routing = "get_help_articles", "public_knowledge"
            articles = knowledge.search(request.message)
            message, articles, answer_fallback = self.intelligence.public_answer(request.message, articles)
            fallback = fallback or answer_fallback
            if not articles:
                case_status, routing = "needs_clarification", "no_supported_answer"
                if uk:
                    message = (
                        "Не знайшов перевіреної інструкції. Уточніть питання або зверніться до оператора."
                    )
            if intent == Intent.TECHNICAL_ISSUE:
                message += (
                    "\n\nЯкщо проблема повторюється, зверніться до оператора."
                    if uk
                    else "\n\nIf this remains unresolved, select a demo customer and request human help."
                )
        else:
            case_status = "needs_clarification"
            message = (
                "I can help with public FAQs, subscription status, billing history, cancellation instructions, refunds, or technical issues. "
                "Please choose one topic or request human help. Multiple account requests are handled one at a time."
            )

            if uk:
                message = "Уточніть, будь ласка, що вас цікавить: підписка, платежі, скасування чи технічна допомога?"

        # No generated model text can set ticket status or claim delivery/resolution.
        response_id, receipt = record_response(self.db, context)
        return ChatResponse(
            response_id=response_id,
            receipt_token=receipt,
            message=message,
            intent=intent,
            confidence=result.classification.confidence,
            requires_authentication=requires_auth,
            sources=[Source(id=a.id, title=a.title, source=a.source) for a in articles],
            data=data,
            ticket=ticket,
            case_status=case_status,
            debug=DebugInfo(
                answer_model=answer_model,
                classification_source=result.source,
                fallback_reason=fallback,
                selected_tool=selected_tool,
                routing_decision=routing,
                execution_result=execution,
            ),
        )
