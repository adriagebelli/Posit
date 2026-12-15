import argparse
import os
from datetime import datetime
from zoneinfo import ZoneInfo
from google import genai
from src.config import validate_config, GEMINI_API_KEY, GEMINI_MODEL
from src.telegram_bot import (
    check_evening_response,
    confirm_updates,
    get_unprocessed_updates,
    send_message,
)
from src.gemini_extractor import process_input_with_gemini
from src.gemini_utils import generate_content_with_retry
from src.notion_sync import (
    create_daily_entry,
    get_active_goals_context,
    get_last_7_days_entries,
    get_latest_daily_entry_for_prompt,
)
from src.weekly_engine import run_weekly_synthesis
from src.monthly_engine import run_monthly_synthesis

MADRID_TZ = ZoneInfo("Europe/Madrid")


def should_run_scheduled_action(target_madrid_hour: int) -> bool:
    if os.getenv("GITHUB_EVENT_NAME") != "schedule":
        return True

    schedule = os.getenv("GITHUB_EVENT_SCHEDULE", "").strip()
    if not schedule:
        print("Avís: GITHUB_EVENT_SCHEDULE buit; s'executa igualment.")
        return True

    parts = schedule.split()
    if len(parts) < 2 or not parts[1].isdigit():
        print(f"Avís: format de cron no reconegut ({schedule!r}); s'executa igualment.")
        return True

    scheduled_utc_hour = int(parts[1])
    now_madrid = datetime.now(MADRID_TZ)
    offset_hours = int(now_madrid.utcoffset().total_seconds() // 3600)
    expected_utc_hour = (target_madrid_hour - offset_hours) % 24

    print(
        f"Filtre horari -> cron='{schedule}' | hora Madrid={now_madrid.strftime('%H:%M')} "
        f"(UTC+{offset_hours}) | UTC cron={scheduled_utc_hour} vs esperada={expected_utc_hour}"
    )
    return scheduled_utc_hour == expected_utc_hour


def build_daily_prompt_instructions(
    previous_entry: dict | None = None,
    active_goals_text: str = "",
) -> str:
    now = datetime.now(MADRID_TZ)
    weekday = now.weekday()  # 0=Dl, 1=Dt, 2=Dc, 3=Dj, 4=Dv, 5=Ds, 6=Dg
    dies = ["dilluns", "dimarts", "dimecres", "dijous", "divendres", "dissabte", "diumenge"]
    nom_dia = dies[weekday]

    temes = []

    if previous_entry and (previous_entry.get("commitment") or previous_entry.get("summary")):
        comp = previous_entry.get("commitment") or previous_entry.get("summary")
        temes.append(
            f"MEMÒRIA ACTIVA D'AHIR (OBRE EL MISSATGE AMB AIXÒ): A l'última entrada ({previous_entry['date']}) "
            f"va quedar marcat aquest pas següent o compromís:\n\"{comp}\"\n"
            "Comença el missatge interpel·lant-lo directament i sense embuts sobre si avui ho ha complert o s'ha escaquejat."
        )

    temes.append(
        "CONTROL D'HÀBITS (OBLIGATORI): Pregunta directament si avui ha posposat l'alarma o s'ha llevat a la primera, i si s'ha fet el llit."
    )
    temes.append(
        "ESTUDI I COST D'OPORTUNITAT (OBLIGATORI): Pregunta si avui ha estudiat, què ha fet exactament i quines altres activitats li han ocupat el dia."
    )
    temes.append(
        "VICTÒRIA DEL DIA (OBLIGATORI): Pregunta per una victòria concreta d'avui i quin detall o decisió l'ha fet possible."
    )

    if weekday < 5:  # Dilluns a Divendres
        temes.append(
            "CLASSES I ENTRENAMENT (OBLIGATORI AVUI): Pregunta com han anat les classes i l'entrenament d'avui, "
            "demanant detalls concrets sobre què ha funcionat bé i què li ha costat més."
        )

    if weekday in [1, 3, 5]:  # Dimarts, Dijous, Dissabte
        temes.append(
            "PROJECTES PERSONALS (TOCA AVUI): Pregunta com avancen els seus projectes personals, "
            "què l'està bloquejant i quin serà el següent pas concret."
        )

    llista_temes = "\n".join(f"{i}. {t}" for i, t in enumerate(temes, start=1))
    goals_block = (
        f"\nCONTEXT D'OBJECTIUS ACTIUS I EXÀMENS (fes-lo servir per pressionar si una data és a prop):\n{active_goals_text}\n"
        if active_goals_text
        else ""
    )

    return (
        f"Avui és {nom_dia}. Ets Pòsit, l'assistent de seguiment nocturn i rendiment personal de l'usuari. "
        "Redacta un missatge per a Telegram en català estàndard, directe, àgil i exigent, però proper "
        "(evita frases tòpiques o excessivament toves com 'regala't una pausa breu'). "
        "Varia l'enfocament cada nit perquè no sembli sempre la mateixa plantilla.\n"
        f"{goals_block}\n"
        "REQUISITS DE CONTINGUT (inclou tots aquests punts de manera específica):\n"
        f"{llista_temes}\n\n"
        "REQUISITS DE QUALITAT I FORMAT:\n"
        "- Formula preguntes concretes que convidin a respondre amb fets (què t'ha costat, què t'ha bloquejat, quin serà el pas següent).\n"
        "- Utilitza sempre català estàndard correcte (escriu 'entrenament' i no 'entreno').\n"
        "- Revisa curosament l'ortografia, els accents, els apòstrofs i la puntuació abans de respondre.\n"
        "- Acaba recordant breument que pot respondre per escrit o amb una nota de veu (i que tot el que hagi anat enviant durant el dia es fusionarà).\n"
        "- NO utilitzis asteriscs (*), guions baixos (_) ni sintaxi Markdown; escriu només text pla i algun emoji puntual."
    )


def run_nudge():
    status = check_evening_response(since_hour=21, since_minute=50)
    if status["has_evening_response"]:
        print("L'usuari ja ha respost aquesta nit; s'omet el recordatori.")
        return

    if status["day_notes_count"] > 0:
        msg = (
            f"⏰ Tens {status['day_notes_count']} nota/es guardada/es del dia, però encara no has tancat "
            "el Pòsit de la nit. 60 segons d'àudio abans de dormir i llestos."
        )
    else:
        msg = "⏰ Encara no has tancat el Pòsit d'avui. 60 segons d'àudio abans de dormir i llestos."

    send_message(msg)


def main():
    parser = argparse.ArgumentParser(description="Pòsit Journal Automation")
    parser.add_argument(
        "--mode",
        choices=["prompt", "ingest", "nudge", "weekly", "monthly"],
        required=True,
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Permet crear una entrada nova a Notion encara que ja n'existeixi una per la mateixa data.",
    )
    args = parser.parse_args()
    validate_config(args.mode)

    try:
        if args.mode == "prompt":
            if not should_run_scheduled_action(22):
                print("Cron fora d'horari actiu a Madrid; s'omet.")
                return

            previous_entry = None
            active_goals = ""
            try:
                previous_entry = get_latest_daily_entry_for_prompt()
            except Exception as e:
                print(f"Avís recuperant l'entrada d'ahir: {e}")
            try:
                active_goals = get_active_goals_context()
            except Exception as e:
                print(f"Avís recuperant Objectius Actius: {e}")

            client = genai.Client(api_key=GEMINI_API_KEY)
            instructions = build_daily_prompt_instructions(
                previous_entry=previous_entry,
                active_goals_text=active_goals,
            )
            dynamic_prompt = generate_content_with_retry(
                lambda: client.models.generate_content(
                    model=GEMINI_MODEL,
                    contents=instructions,
                )
            ).text

            send_message(f"☕ Pòsit de la nit\n\n{dynamic_prompt}")

        elif args.mode == "nudge":
            if not should_run_scheduled_action(23):
                print("Cron fora d'horari actiu a Madrid; s'omet.")
                return
            run_nudge()

        elif args.mode == "ingest":
            if not should_run_scheduled_action(2):
                print("Cron fora d'horari actiu a Madrid; s'omet.")
                return

            update_bundle = get_unprocessed_updates()
            if not update_bundle:
                print("No hi ha cap missatge o àudio nou pendent a Telegram.")
                return

            recent_history_text = ""
            active_goals_text = ""
            try:
                recent_history_text = get_last_7_days_entries().get("text", "")
            except Exception as e:
                print(f"Avís llegint historial recent: {e}")
            try:
                active_goals_text = get_active_goals_context()
            except Exception as e:
                print(f"Avís llegint Objectius Actius: {e}")

            total_notes = len(update_bundle["items"])
            print(f"Processant {total_notes} missatge/s acumulat/s del dia amb Gemini...")
            parsed_data = process_input_with_gemini(
                update_bundle,
                recent_history_text=recent_history_text,
                active_goals_text=active_goals_text,
            )

            print("Guardant a Notion...")
            page_url, already_existed = create_daily_entry(
                parsed_data,
                message_timestamp=update_bundle["last_timestamp"],
                allow_duplicate=args.force,
            )

            if already_existed:
                send_message(
                    f"ℹ️ Ja existia una entrada a Notion per a aquesta data (no s'ha duplicat).\n"
                    f"🔗 Notion: {page_url}"
                )
            else:
                alarma_icon = "✅" if parsed_data.no_snooze else "❌"
                llit_icon = "✅" if parsed_data.bed_made else "❌"

                missatge_confirmacio = (
                    f"✅ Entrada registrada a Pòsit! ({total_notes} notes fusionades)\n\n"
                    f"⏰ Alarma a la 1a: {alarma_icon} | 🛏️ Llit fet: {llit_icon}\n"
                    f"🧠 Resum: {parsed_data.summary}\n"
                    f"🔥 Victòria: {parsed_data.daily_win}\n\n"
                    f"🎯 Compromís per a demà:\n{parsed_data.tomorrow_commitment}\n\n"
                    f"💡 Anàlisi i feedback:\n{parsed_data.actionable_feedback}\n\n"
                    f"🔗 Notion: {page_url}"
                )
                send_message(missatge_confirmacio)

            confirm_updates(update_bundle["next_offset"])

        elif args.mode == "weekly":
            if not should_run_scheduled_action(19):
                print("Cron fora d'horari actiu a Madrid; s'omet.")
                return
            print("Generant revisió setmanal...")
            run_weekly_synthesis()

        elif args.mode == "monthly":
            if not should_run_scheduled_action(19):
                print("Cron fora d'horari actiu a Madrid; s'omet.")
                return
            print("Generant tancament mensual...")
            run_monthly_synthesis()

    except Exception as error:
        try:
            send_message(f"⚠️ Error a Pòsit (--mode {args.mode}): {type(error).__name__}: {error}")
        except Exception:
            pass
        raise


if __name__ == "__main__":
    main()