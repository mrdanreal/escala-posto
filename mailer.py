import html as html_lib
import json
import logging
import os
import smtplib
import urllib.error
import urllib.request
from email.message import EmailMessage
from typing import Any, Union

logger = logging.getLogger("escala.mailer")

_DEV_OUTBOX_MAX = 50
_dev_outbox: list[dict[str, Any]] = []


def get_dev_outbox() -> list[dict[str, Any]]:
    return list(_dev_outbox)


def clear_dev_outbox() -> None:
    _dev_outbox.clear()


def _mail_from() -> str:
    return (os.environ.get("MAIL_FROM") or "Escala Legal <no-reply@escalalegal.com.br>").strip()


def get_email_provider_info() -> dict[str, Any]:
    resend_key = (os.environ.get("RESEND_API_KEY") or "").strip()
    smtp_host = (os.environ.get("SMTP_HOST") or "").strip()
    if resend_key:
        provider = "resend"
        configured = True
    elif smtp_host:
        provider = "smtp"
        configured = True
    else:
        provider = "log_fallback"
        configured = False
    return {
        "provider": provider,
        "configured": configured,
        "mail_from": _mail_from(),
    }


def _send_via_resend(recipients: list[str], subject: str, html: str, text: str) -> dict[str, Any]:
    api_key = (os.environ.get("RESEND_API_KEY") or "").strip()
    payload: dict[str, Any] = {
        "from": _mail_from(),
        "to": recipients,
        "subject": subject,
        "html": html,
    }
    if text:
        payload["text"] = text
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        "https://api.resend.com/emails",
        data=data,
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
            "User-Agent": "EscalaLegal-Mailer/1.0",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=8) as resp:
            body = json.loads(resp.read().decode("utf-8") or "{}")
            return {"sent": True, "provider": "resend", "message_id": body.get("id"), "error": None}
    except urllib.error.HTTPError as exc:
        err_body = ""
        try:
            err_body = exc.read().decode("utf-8", errors="ignore")[:200]
        except Exception:
            pass
        logger.warning("Resend HTTP error %s: %s", exc.code, err_body)
        return {"sent": False, "provider": "resend", "message_id": None, "error": f"HTTP {exc.code}"}
    except Exception as exc:
        logger.warning("Resend send error: %s", exc)
        return {"sent": False, "provider": "resend", "message_id": None, "error": str(exc)}


def _send_via_smtp(recipients: list[str], subject: str, html: str, text: str) -> dict[str, Any]:
    host = (os.environ.get("SMTP_HOST") or "").strip()
    port = int((os.environ.get("SMTP_PORT") or "587").strip())
    user = (os.environ.get("SMTP_USER") or "").strip()
    password = os.environ.get("SMTP_PASSWORD") or ""
    use_ssl = (os.environ.get("SMTP_USE_SSL") or "").strip().lower() in ("1", "true", "yes")
    use_tls = (os.environ.get("SMTP_USE_TLS") or "true").strip().lower() in ("1", "true", "yes")

    msg = EmailMessage()
    msg["From"] = _mail_from()
    msg["To"] = ", ".join(recipients)
    msg["Subject"] = subject
    msg.set_content(text or "Visualize este e-mail em um cliente compatível com HTML.")
    msg.add_alternative(html, subtype="html")

    try:
        if use_ssl:
            with smtplib.SMTP_SSL(host, port, timeout=10) as srv:
                if user:
                    srv.login(user, password)
                srv.send_message(msg)
        else:
            with smtplib.SMTP(host, port, timeout=10) as srv:
                if use_tls:
                    srv.starttls()
                if user:
                    srv.login(user, password)
                srv.send_message(msg)
        return {"sent": True, "provider": "smtp", "message_id": None, "error": None}
    except Exception as exc:
        logger.warning("SMTP send error: %s", exc)
        return {"sent": False, "provider": "smtp", "message_id": None, "error": str(exc)}


def send_email(
    to: Union[str, list[str]],
    subject: str,
    html: str,
    text: str = "",
) -> dict[str, Any]:
    recipients = [to.strip()] if isinstance(to, str) else [str(r).strip() for r in to if str(r).strip()]
    if not recipients:
        return {"sent": False, "provider": "none", "message_id": None, "error": "Nenhum destinatário informado."}

    info = get_email_provider_info()
    if info["provider"] == "resend":
        return _send_via_resend(recipients, subject, html, text)
    if info["provider"] == "smtp":
        return _send_via_smtp(recipients, subject, html, text)

    entry = {
        "to": recipients,
        "from": info["mail_from"],
        "subject": subject,
        "text": text,
        "html": html,
    }
    _dev_outbox.append(entry)
    if len(_dev_outbox) > _DEV_OUTBOX_MAX:
        del _dev_outbox[:-_DEV_OUTBOX_MAX]
    logger.info("[MAILER FALLBACK] to=%s subject=%s", recipients, subject)
    return {"sent": True, "provider": "log_fallback", "message_id": None, "error": None}


def send_welcome_email(
    to_email: str,
    username: str,
    org_name: str,
    trial_days: int,
    promo_code: str = "",
    verify_url: str = "",
) -> dict[str, Any]:
    safe_username = html_lib.escape(username)
    safe_org = html_lib.escape(org_name)
    safe_promo = html_lib.escape(promo_code) if promo_code else ""
    safe_verify_url = html_lib.escape(verify_url.strip()) if verify_url and verify_url.strip() else ""

    promo_line = f"<p>Cupom aplicado: <strong>{safe_promo}</strong>.</p>" if safe_promo else ""
    promo_txt = f"\nCupom aplicado: {promo_code}." if promo_code else ""
    verify_html = (
        f'<p><strong>Confirme seu e-mail para liberar a geração e publicação de escalas:</strong><br/>'
        f'<a href="{safe_verify_url}">Clique aqui para confirmar seu e-mail</a></p>'
        if safe_verify_url
        else ""
    )
    verify_txt = (
        f"\nConfirme seu e-mail para liberar a geração e publicação de escalas:\n{verify_url.strip()}\n"
        if safe_verify_url
        else ""
    )
    subject = f"Bem-vindo ao Escala Legal 5x2 — {org_name}"
    html = (
        f"<p>Olá, <strong>{safe_username}</strong>!</p>"
        f"<p>Sua conta da organização <strong>{safe_org}</strong> foi criada com sucesso no <strong>Escala Legal 5x2</strong>.</p>"
        f"<p>Você possui <strong>{int(trial_days)} dias de teste gratuito</strong> para montar turnos, cadastrar sua equipe e gerar escalas CLT 5x2 auditadas.</p>"
        f"{verify_html}"
        f"{promo_line}"
        "<p>Lembrete legal: o Escala Legal é uma ferramenta de apoio algorítmico; revise sempre a escala final e as convenções coletivas (CCT/ACT) locais com seu departamento pessoal/contador.</p>"
    )
    text = (
        f"Olá, {username}!\n\n"
        f"Sua conta da organização {org_name} foi criada com sucesso no Escala Legal 5x2.\n"
        f"Você possui {int(trial_days)} dias de teste gratuito.{promo_txt}\n"
        f"{verify_txt}"
    )
    return send_email(to_email, subject, html, text)


def send_email_verification_email(
    to_email: str,
    username: str,
    org_name: str,
    verify_url: str,
    expires_hours: int = 24,
) -> dict[str, Any]:
    safe_username = html_lib.escape(username)
    safe_org = html_lib.escape(org_name)
    safe_url = html_lib.escape(verify_url.strip())
    subject = "Escala Legal 5x2 — Confirme seu e-mail"
    html = (
        f"<p>Olá, <strong>{safe_username}</strong>!</p>"
        f"<p>Para liberar a geração e publicação de escalas da organização <strong>{safe_org}</strong>, confirme seu endereço de e-mail clicando no link abaixo (válido por {int(expires_hours)} horas):</p>"
        f'<p><a href="{safe_url}">Confirmar meu e-mail</a></p>'
        "<p>Se você não criou esta conta, ignore este e-mail com segurança.</p>"
    )
    text = (
        f"Olá, {username}!\n\n"
        f"Confirme seu e-mail para liberar a geração e publicação de escalas de {org_name} (válido por {int(expires_hours)} horas):\n"
        f"{verify_url.strip()}\n\n"
        "Se você não criou esta conta, ignore este e-mail.\n"
    )
    return send_email(to_email, subject, html, text)


def send_password_reset_email(
    to_email: str,
    username: str,
    reset_url: str,
    token: str,
    expires_minutes: int = 60,
) -> dict[str, Any]:
    safe_username = html_lib.escape(username)
    safe_reset_url = html_lib.escape(reset_url)
    safe_token = html_lib.escape(token)
    subject = "Escala Legal 5x2 — Recuperação de senha"
    html = (
        f"<p>Olá, <strong>{safe_username}</strong>.</p>"
        "<p>Recebemos uma solicitação para redefinir a senha da sua conta no <strong>Escala Legal 5x2</strong>.</p>"
        f'<p><a href="{safe_reset_url}">Clique aqui para definir uma nova senha</a></p>'
        f"<p>Se preferir, copie o código de recuperação abaixo na tela de redefinição (válido por {int(expires_minutes)} minutos):</p>"
        f"<p><code>{safe_token}</code></p>"
        "<p>Se você não solicitou esta alteração, ignore este e-mail com segurança.</p>"
    )
    text = (
        f"Olá, {username}.\n\n"
        f"Use o link abaixo para redefinir sua senha (válido por {int(expires_minutes)} minutos):\n"
        f"{reset_url}\n\n"
        f"Token de recuperação: {token}\n\n"
        "Se você não solicitou esta alteração, ignore este e-mail.\n"
    )
    return send_email(to_email, subject, html, text)


def send_schedule_published_email(
    to_emails: list[str],
    station_name: str,
    start_date: str,
    end_date: str,
    legal_hash: str,
    event: str = "schedule.published",
) -> dict[str, Any]:
    if not to_emails:
        return {"sent": False, "provider": "none", "message_id": None, "error": "Sem destinatários."}
    action = "retificada e republicada" if event == "schedule.retified" else "publicada e congelada"
    safe_station = html_lib.escape(station_name)
    safe_start = html_lib.escape(start_date)
    safe_end = html_lib.escape(end_date)
    safe_hash = html_lib.escape(legal_hash)
    subject = f"Escala Legal 5x2 — Escala {action} ({station_name}: {start_date} a {end_date})"
    html = (
        f"<p>A escala do posto <strong>{safe_station}</strong> ({safe_start} a {safe_end}) foi {action}.</p>"
        f"<p>Assinatura SHA-256 do Laudo Técnico-Trabalhista: <code>{safe_hash}</code></p>"
        "<p>Acesse o Escala Legal 5x2 para baixar o CSV de Folha/Contabilidade e o CSV de Ponto (REP-P).</p>"
    )
    text = (
        f"A escala do posto {station_name} ({start_date} a {end_date}) foi {action}.\n"
        f"Assinatura SHA-256: {legal_hash}\n"
    )
    return send_email(to_emails, subject, html, text)


def send_waitlist_admin_notification_email(
    to_email: str,
    name: str,
    station_name: str,
    lead_email: str,
    whatsapp: str = "",
    source: str = "signup_limit",
    is_update: bool = False,
) -> dict[str, Any]:
    action_lbl = "Atualização de lead" if is_update else "Novo lead"
    subject = f"Escala Legal — {action_lbl} na fila de espera ({station_name})"
    whatsapp_display = whatsapp.strip() if whatsapp and whatsapp.strip() else "Não informado"
    safe_name = html_lib.escape(name)
    safe_station = html_lib.escape(station_name)
    safe_email = html_lib.escape(lead_email)
    safe_whatsapp = html_lib.escape(whatsapp_display)
    safe_source = html_lib.escape(source or "signup_limit")
    html = (
        f"<p><strong>{html_lib.escape(action_lbl)} na fila de espera do Escala Legal</strong></p>"
        "<ul>"
        f"<li><strong>Nome:</strong> {safe_name}</li>"
        f"<li><strong>Posto / Rede:</strong> {safe_station}</li>"
        f"<li><strong>E-mail:</strong> {safe_email}</li>"
        f"<li><strong>WhatsApp:</strong> {safe_whatsapp}</li>"
        f"<li><strong>Origem:</strong> {safe_source}</li>"
        "</ul>"
        "<p>Acesse o Painel Superadmin (&rarr; <strong>Fila de Espera</strong>) para acompanhar o lead e enviar um convite beta quando abrir vaga.</p>"
    )
    text = (
        f"{action_lbl} na fila de espera do Escala Legal\n\n"
        f"Nome: {name}\n"
        f"Posto / Rede: {station_name}\n"
        f"E-mail: {lead_email}\n"
        f"WhatsApp: {whatsapp_display}\n"
        f"Origem: {source or 'signup_limit'}\n"
    )
    return send_email(to_email, subject, html, text)


def send_waitlist_confirmation_email(
    to_email: str,
    name: str,
    station_name: str,
    support_email: str = "suporte@escalalegal.com.br",
) -> dict[str, Any]:
    subject = "Escala Legal — Você está na nossa fila de espera!"
    safe_name = html_lib.escape(name)
    safe_station = html_lib.escape(station_name)
    safe_support = html_lib.escape(support_email)
    html = (
        f"<p>Olá, <strong>{safe_name}</strong>!</p>"
        f"<p>Recebemos seus dados para o posto <strong>{safe_station}</strong> e confirmamos que você já está na nossa <strong>fila de espera</strong> do Escala Legal.</p>"
        "<p>Nosso lote atual de cadastros públicos foi preenchido, mas assim que uma nova vaga abrir entraremos em contato com você por e-mail ou WhatsApp.</p>"
        f'<p>Se precisar falar com a gente antes disso, basta responder ou escrever para <a href="mailto:{safe_support}">{safe_support}</a>.</p>'
        "<p>Um abraço,<br/>Equipe Escala Legal</p>"
    )
    text = (
        f"Olá, {name}!\n\n"
        f"Recebemos seus dados para o posto {station_name} e confirmamos que você está na nossa fila de espera do Escala Legal.\n"
        "Entraremos em contato assim que uma nova vaga abrir.\n\n"
        f"Qualquer dúvida, fale com a gente em {support_email}.\n"
        "Equipe Escala Legal\n"
    )
    return send_email(to_email, subject, html, text)


def send_support_request_notification_email(
    to_email: str,
    *,
    request_id: int,
    requester_name: str,
    requester_email: str = "",
    requester_phone: str = "",
    organization_name: str = "",
    station_name: str = "",
    category: str = "duvida",
    subject_line: str = "",
    message: str = "",
    context_view: str = "",
) -> dict[str, Any]:
    category_labels = {
        "setup": "Configuração inicial (setup)",
        "escala": "Geração / ajuste de escala",
        "cobranca": "Plano e cobrança",
        "bug": "Problema / bug",
        "duvida": "Dúvida de uso",
    }
    cat_label = category_labels.get((category or "duvida").strip().lower(), category or "duvida")
    org_display = organization_name.strip() if organization_name and organization_name.strip() else "Não informada"
    station_display = station_name.strip() if station_name and station_name.strip() else "Não informado"
    email_display = requester_email.strip() if requester_email and requester_email.strip() else "Não informado"
    phone_display = requester_phone.strip() if requester_phone and requester_phone.strip() else "Não informado"
    view_display = context_view.strip() if context_view and context_view.strip() else "—"

    subject = f"Escala Legal — Chamado de suporte #{request_id} ({cat_label}): {subject_line}"
    html = (
        f"<p><strong>Novo chamado de suporte #{request_id}</strong></p>"
        "<ul>"
        f"<li><strong>Organização:</strong> {html_lib.escape(org_display)}</li>"
        f"<li><strong>Posto:</strong> {html_lib.escape(station_display)}</li>"
        f"<li><strong>Solicitante:</strong> {html_lib.escape(requester_name)}</li>"
        f"<li><strong>E-mail:</strong> {html_lib.escape(email_display)}</li>"
        f"<li><strong>WhatsApp / Telefone:</strong> {html_lib.escape(phone_display)}</li>"
        f"<li><strong>Categoria:</strong> {html_lib.escape(cat_label)}</li>"
        f"<li><strong>Tela de origem:</strong> {html_lib.escape(view_display)}</li>"
        f"<li><strong>Assunto:</strong> {html_lib.escape(subject_line)}</li>"
        "</ul>"
        f"<p><strong>Mensagem:</strong><br/>{html_lib.escape(message).replace(chr(10), '<br/>')}</p>"
        "<p>Acesse o Painel Superadmin (&rarr; <strong>Suporte</strong>) para responder, atualizar o status e registrar notas internas.</p>"
    )
    text = (
        f"Novo chamado de suporte #{request_id}\n\n"
        f"Organização: {org_display}\n"
        f"Posto: {station_display}\n"
        f"Solicitante: {requester_name}\n"
        f"E-mail: {email_display}\n"
        f"WhatsApp / Telefone: {phone_display}\n"
        f"Categoria: {cat_label}\n"
        f"Tela de origem: {view_display}\n"
        f"Assunto: {subject_line}\n\n"
        f"Mensagem:\n{message}\n"
    )
    return send_email(to_email, subject, html, text)


def send_beta_feedback_notification_email(
    to_email: str,
    *,
    feedback_id: int,
    organization_name: str = "",
    station_name: str = "",
    respondent_name: str = "",
    respondent_email: str = "",
    rating: int = 5,
    would_subscribe: str = "talvez",
    best_part: str = "",
    improvement_or_blocker: str = "",
    trigger_context: str = "manual",
) -> dict[str, Any]:
    intent_labels = {
        "sim": "Sim, assinaria",
        "talvez": "Talvez",
        "nao": "Não assinaria agora",
    }
    trigger_labels = {
        "first_publish": "Após 1ª escala publicada",
        "trial_ending": "Banner de fim do período de teste",
        "trial_expired": "Período de teste encerrado",
        "manual": "Botão Avaliar Beta",
        "email_link": "Link enviado por e-mail (/app#feedback)",
    }
    intent_lbl = intent_labels.get((would_subscribe or "talvez").strip().lower(), would_subscribe or "talvez")
    trig_lbl = trigger_labels.get((trigger_context or "manual").strip().lower(), trigger_context or "manual")
    org_display = organization_name.strip() if organization_name and organization_name.strip() else "Não informada"
    station_display = station_name.strip() if station_name and station_name.strip() else "Não informado"
    resp_display = respondent_name.strip() if respondent_name and respondent_name.strip() else "Não informado"
    email_display = respondent_email.strip() if respondent_email and respondent_email.strip() else "Não informado"
    best_display = best_part.strip() if best_part and best_part.strip() else "—"
    blocker_display = improvement_or_blocker.strip() if improvement_or_blocker and improvement_or_blocker.strip() else "—"

    subject = f"Escala Legal — Feedback Beta #{feedback_id} ({rating}/5 • {intent_lbl}) — {org_display}"
    html = (
        f"<p><strong>Novo feedback do beta #{feedback_id}</strong></p>"
        "<ul>"
        f"<li><strong>Organização:</strong> {html_lib.escape(org_display)}</li>"
        f"<li><strong>Posto:</strong> {html_lib.escape(station_display)}</li>"
        f"<li><strong>Respondente:</strong> {html_lib.escape(resp_display)} ({html_lib.escape(email_display)})</li>"
        f"<li><strong>Nota:</strong> {int(rating)} / 5</li>"
        f"<li><strong>Intenção de assinatura:</strong> {html_lib.escape(intent_lbl)}</li>"
        f"<li><strong>Origem:</strong> {html_lib.escape(trig_lbl)}</li>"
        "</ul>"
        f"<p><strong>O que mais ajudou:</strong><br/>{html_lib.escape(best_display).replace(chr(10), '<br/>')}</p>"
        f"<p><strong>O que travou ou faltou:</strong><br/>{html_lib.escape(blocker_display).replace(chr(10), '<br/>')}</p>"
        "<p>Acesse o Painel Superadmin (&rarr; <strong>Feedback Beta</strong>) para registrar notas internas e acompanhar todas as avaliações.</p>"
    )
    text = (
        f"Novo feedback do beta #{feedback_id}\n\n"
        f"Organização: {org_display}\n"
        f"Posto: {station_display}\n"
        f"Respondente: {resp_display} ({email_display})\n"
        f"Nota: {int(rating)} / 5\n"
        f"Intenção de assinatura: {intent_lbl}\n"
        f"Origem: {trig_lbl}\n\n"
        f"O que mais ajudou:\n{best_display}\n\n"
        f"O que travou ou faltou:\n{blocker_display}\n"
    )
    return send_email(to_email, subject, html, text)


def send_beta_feedback_invitation_email(
    to_emails: Union[str, list[str]],
    *,
    organization_name: str,
    recipient_name: str = "",
    feedback_url: str,
    support_email: str = "suporte@escalalegal.com.br",
) -> dict[str, Any]:
    greeting = f"Olá, {recipient_name.strip()}!" if recipient_name and recipient_name.strip() else "Olá!"
    safe_greeting = html_lib.escape(greeting)
    safe_org = html_lib.escape(organization_name.strip() or "seu posto")
    safe_url = html_lib.escape(feedback_url.strip())
    safe_support = html_lib.escape((support_email or "suporte@escalalegal.com.br").strip())

    subject = f"Escala Legal — Como está sendo sua experiência no beta? ({organization_name})"
    html = (
        f"<p>{safe_greeting}</p>"
        f"<p>Queremos ouvir sua opinião sobre o uso do <strong>Escala Legal</strong> em <strong>{safe_org}</strong>.</p>"
        "<p>Leva menos de <strong>30 segundos</strong> para dar sua nota, contar o que mais ajudou na rotina do posto e apontar o que ainda podemos melhorar.</p>"
        f'<p><a href="{safe_url}">Clique aqui para responder o feedback rápido do beta</a></p>'
        f'<p>Se preferir responder por e-mail ou precisar de ajuda, escreva para <a href="mailto:{safe_support}">{safe_support}</a>.</p>'
        "<p>Muito obrigado por ajudar a construir o Escala Legal!<br/>Equipe Escala Legal</p>"
    )
    text = (
        f"{greeting}\n\n"
        f"Queremos ouvir sua opinião sobre o uso do Escala Legal em {organization_name}.\n"
        "Leva menos de 30 segundos para responder nosso feedback rápido do beta:\n"
        f"{feedback_url}\n\n"
        f"Se preferir responder por e-mail ou precisar de ajuda, escreva para {support_email}.\n\n"
        "Equipe Escala Legal\n"
    )
    return send_email(to_emails, subject, html, text)
