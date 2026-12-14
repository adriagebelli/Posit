from datetime import datetime
from zoneinfo import ZoneInfo
from pydantic import BaseModel
from google import genai
from google.genai import types
from src.config import GEMINI_API_KEY, GEMINI_MODEL
from src.gemini_utils import generate_content_with_retry
from src.notion_sync import (
    create_weekly_review_entry,
    get_active_goals_context,
    get_last_7_days_entries,
)
from src.telegram_bot import send_message


class WeeklyReviewOutput(BaseModel):
    full_report: str
    key_actions: str


def run_weekly_synthesis():
    weekly_data = get_last_7_days_entries()
    if not weekly_data["text"]:
        send_message("⚠️ No s'han trobat entrades dels últims 7 dies per generar la revisió setmanal.")
        return

    goals_text = get_active_goals_context()
    alarm_fails = weekly_data["alarm_fails"]
    bed_fails = weekly_data["bed_fails"]
    days_with_any_fail = weekly_data["days_with_any_fail"]
    total_days = weekly_data["total_days"]
    missed_days = weekly_data["missed_days"]

    habit_summary = (
        f"Dies registrats: {total_days}/7 (sense registre: {missed_days}) | "
        f"Fallades alarma: {alarm_fails} | Fallades llit: {bed_fails} | "
        f"Ànim mitjà: {weekly_data['avg_mood'] or 'N/D'}/5 | "
        f"Energia mitjana: {weekly_data['avg_energy'] or 'N/D'}/5"
    )

    if alarm_fails > 1 or bed_fails > 1 or days_with_any_fail > 1 or missed_days > 1:
        habit_instruction = (
            f"ATENCIÓ - BRONCA OBLIGATÒRIA: Aquesta setmana ({habit_summary}), l'usuari ha fallat els hàbits matinals "
            "o la constància de registre més d'un dia. Dedica el primer apartat a fotre-li una bona bronca directa i exigent: "
            "deixa-li clar que posposar l'alarma, deixar el llit sense fer o desaparèixer sense registrar dies és fallar en el mínim bàsic "
            "i que la setmana vinent s'ha d'esforçar molt més."
        )
    else:
        habit_instruction = (
            f"CONTROL D'HÀBITS SUPERAT: Aquesta setmana ({habit_summary}) ha mantingut el compromís. "
            "Reconeix-li la disciplina i anima'l a mantenir el nivell."
        )

    goals_block = (
        f"OBJECTIUS ACTIUS I COMPTES ENRERE REALS:\n{goals_text}\n\n"
        if goals_text
        else ""
    )

    client = genai.Client(api_key=GEMINI_API_KEY)
    prompt = (
        f"{goals_block}"
        f"Aquí tens el registre dels últims 7 dies de Pòsit ({weekly_data['start_date']} a {weekly_data['end_date']}):\n\n"
        f"{weekly_data['text']}\n\n"
        f"{habit_instruction}\n\n"
        "Genera la revisió setmanal en català estàndard impecable (revisa ortografia i accents; "
        "text pla SENSE asteriscs ni Markdown):\n"
        "- full_report: Informe complet estructurat en:\n"
        "  1. Veredicte d'hàbits (Alarma a la 1a, Llit fet i constància).\n"
        "  2. Èxits principals de la setmana (victòries, entrenaments, projectes i estudis).\n"
        "  3. Patrons de cansament, distraccions i distància real respecte als Objectius Actius i dates d'exàmens.\n"
        "  4. Exactament 3 accions concretes per a la setmana vinent.\n"
        "- key_actions: Només les 3 accions concretes numerades (1., 2., 3.)."
    )

    response = generate_content_with_retry(
        lambda: client.models.generate_content(
            model=GEMINI_MODEL,
            contents=prompt,
            config=types.GenerateContentConfig(
                response_mime_type="application/json",
                response_schema=WeeklyReviewOutput,
                temperature=0.25,
            ),
        )
    )

    if response.parsed is None:
        raise ValueError("Gemini no ha retornat un JSON vàlid per a WeeklyReviewOutput.")

    parsed = response.parsed
    now = datetime.now(ZoneInfo("Europe/Madrid"))
    iso = now.isocalendar()
    week_title = f"Setmana {iso.week} ({iso.year})"

    page_url = create_weekly_review_entry(
        synthesis_text=parsed.full_report,
        week_title=week_title,
        habit_summary=habit_summary,
        key_actions_text=parsed.key_actions,
        start_date=weekly_data["start_date"],
        end_date=weekly_data["end_date"],
    )

    message = (
        f"🏆 Revisió Setmanal Pòsit ({week_title})\n"
        f"📊 {habit_summary}\n\n"
        f"{parsed.full_report}\n\n"
        f"📄 Veure a Notion: {page_url}"
    )
    send_message(message)
