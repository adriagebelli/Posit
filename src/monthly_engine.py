from pydantic import BaseModel
from google import genai
from google.genai import types
from src.config import GEMINI_API_KEY, GEMINI_MODEL
from src.gemini_utils import generate_content_with_retry
from src.notion_sync import (
    create_monthly_review_entry,
    get_active_goals_context,
    get_previous_month_data,
)
from src.telegram_bot import send_message


class MonthlyReviewOutput(BaseModel):
    full_macro_report: str
    structural_changes: str


def run_monthly_synthesis():
    data = get_previous_month_data()
    if data["registered_days"] == 0 and not data["weekly_reviews_text"]:
        send_message(
            f"⚠️ No s'han trobat dades del mes de {data['month_label']} per fer el tancament mensual."
        )
        return

    goals_text = get_active_goals_context()
    summary_line = (
        f"Registre: {data['registered_days']}/{data['days_in_month']} dies ({data['consistency_pct']}%) | "
        f"Alarma 1a: {data['total_alarm_pct']}% | Llit fet: {data['total_bed_pct']}% | "
        f"Millor: {data['best_week']} | Pitjor: {data['worst_week']}"
    )

    goals_block = (
        f"OBJECTIUS ACTIUS ACTUALS:\n{goals_text}\n\n" if goals_text else ""
    )

    client = genai.Client(api_key=GEMINI_API_KEY)
    prompt = (
        f"Ets Pòsit fent el TANCAMENT MENSUAL MACRO del mes de {data['month_label']}.\n\n"
        f"{goals_block}"
        f"MÈTRIQUES REALMENT CALCULADES DEL MES ({data['start_date']} a {data['end_date']}):\n"
        f"Resum global: {summary_line}\n"
        f"Evolució setmana a setmana:\n{data['weekly_metrics_text'] or 'Sense dades diàries.'}\n\n"
        f"REVISIONS SETMANALS DEL MES ANTERIOR:\n"
        f"{data['weekly_reviews_text'] or 'Sense revisions setmanals registrades.'}\n\n"
        "Genera una fotografia macro rigorosa en català estàndard impecable "
        "(text pla SENSE asteriscs ni Markdown):\n"
        "- full_macro_report: Informe complet estructurat en:\n"
        "  1. Evolució d'hàbits en % (anàlisi de la tendència setmana a setmana i constància global).\n"
        "  2. Millor i pitjor setmana del mes (per què una va funcionar i per què l'altra va caure).\n"
        "  3. Patrons crònics: comportaments, excuses o bloquejos que fa 4 setmanes que arrossega sense resoldre.\n"
        "  4. Canvis estructurals obligatoris per al mes nou (hàbits, sistema d'estudi, descans o gestió del temps).\n"
        "- structural_changes: Llista numerada i concisa dels 3-4 canvis estructurals clau per al mes nou."
    )

    response = generate_content_with_retry(
        lambda: client.models.generate_content(
            model=GEMINI_MODEL,
            contents=prompt,
            config=types.GenerateContentConfig(
                response_mime_type="application/json",
                response_schema=MonthlyReviewOutput,
                temperature=0.25,
            ),
        )
    )

    if response.parsed is None:
        raise ValueError("Gemini no ha retornat un JSON vàlid per a MonthlyReviewOutput.")

    parsed = response.parsed
    page_url = create_monthly_review_entry(
        report_text=parsed.full_macro_report,
        structural_changes=parsed.structural_changes,
        month_label=data["month_label"],
        summary_line=summary_line,
        start_date=data["start_date"],
        end_date=data["end_date"],
    )

    message = (
        f"🗓️ Tancament Mensual Pòsit ({data['month_label']})\n"
        f"📊 {summary_line}\n\n"
        f"{parsed.full_macro_report}\n\n"
        f"📄 Veure a Notion: {page_url}"
    )
    send_message(message)
