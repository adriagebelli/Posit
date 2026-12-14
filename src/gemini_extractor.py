import os
from typing import List
from pydantic import BaseModel, Field
from google import genai
from google.genai import types
from src.config import GEMINI_API_KEY, GEMINI_MODEL
from src.gemini_utils import generate_content_with_retry


class DailyJournalEntry(BaseModel):
    summary: str
    daily_win: str
    mood: int = Field(ge=1, le=5)
    energy: int = Field(ge=1, le=5)
    no_snooze: bool
    bed_made: bool
    tags: List[str]
    tomorrow_commitment: str
    actionable_feedback: str
    full_transcription: str


def process_input_with_gemini(
    input_data: dict,
    recent_history_text: str = "",
    active_goals_text: str = "",
) -> DailyJournalEntry:
    client = genai.Client(api_key=GEMINI_API_KEY)

    # Suporta tant el nou paquet múltiple {"items": [...]} com el format antic d'un sol missatge
    items = input_data["items"] if "items" in input_data else [input_data]

    goals_block = (
        f"OBJECTIUS ACTIUS I COMPTES ENRERE REALS:\n{active_goals_text}\n\n"
        if active_goals_text
        else "OBJECTIUS ACTIUS: No definits.\n\n"
    )
    history_block = (
        f"HISTORIAL DELS ÚLTIMS 7 DIES A NOTION:\n{recent_history_text}\n\n"
        if recent_history_text
        else ""
    )

    prompt = (
        "Ets Pòsit, un analista de rendiment i coach psicològic molt rigorós.\n"
        "A continuació rebràs totes les notes de text i/o notes de veu que l'usuari ha enviat "
        "durant les últimes 24 hores en ordre cronològic. Fusiona-les en una única anàlisi completa del dia.\n\n"
        f"{goals_block}"
        f"{history_block}"
        "Extreu les dades segons l'esquema JSON en català estàndard sense faltes d'ortografia "
        "(text pla SENSE asteriscs, guions baixos ni Markdown):\n"
        "- summary: Resum complet, detallat i cronològic de tota la jornada, sense límit de frases ni de caràcters.\n"
        "- daily_win: La victòria o assoliment principal del dia.\n"
        "- mood: Estat d'ànim de l'1 al 5.\n"
        "- energy: Nivell d'energia de l'1 al 5.\n"
        "- no_snooze: True NOMÉS si indica clarament que s'ha llevat a la primera o NO ha posposat l'alarma.\n"
        "- bed_made: True NOMÉS si indica clarament que s'ha fet el llit.\n"
        "- tags: Etiquetes rellevants en català estàndard sense comes (ex: Entrenament, Universitat, Projectes, Estudi, Hàbits).\n"
        "- tomorrow_commitment: Un compromís concret, curt i verificable per a demà (1-2 frases) que li puguis reclamar "
        "demà a la nit (ex: 'Desencallar el tema X i fer 2 hores d'exercicis d'Y abans de sopar').\n"
        "- actionable_feedback: Anàlisi profunda, estructurada en diversos paràgrafs separats per línia en blanc "
        "(PROHIBIT resumir-ho en un sol paràgraf). Ha d'incloure:\n"
        "  1) Anàlisi mental del dia i patrons repetits comparant amb l'historial dels últims 7 dies.\n"
        "  2) Auditoria estricta d'estudi i cost d'oportunitat creuant-ho amb els Objectius Actius i els dies exactes que falten per a cada examen o fita: "
        "si ha dedicat temps a coses secundàries o ha estudiat poc, digues-li sense filtres què no hauria d'haver fet i on hauria d'haver posat aquelles hores.\n"
        "  3) Crítica psicològica estricta pels errors o fallades d'hàbits + reconeixement sincer dels encerts reals.\n"
        "  4) Pla tàctic per millorar el dia següent (i pla d'estudi pràctic en 3-4 passos si va malament en una assignatura).\n"
        "- full_transcription: Transcripció completa, neta i cronològica (amb les hores) de tots els missatges i àudios del dia."
    )

    contents = [prompt, "ENTRADES DEL DIA EN ORDRE CRONOLÒGIC:"]
    uploaded_refs = []
    local_audio_paths = []

    try:
        for idx, item in enumerate(items, start=1):
            time_tag = item.get("time_str", "Sense hora")
            if item["type"] == "voice":
                local_audio_paths.append(item["path"])
                ref = client.files.upload(file=item["path"])
                uploaded_refs.append(ref)
                contents.append(f"[{idx}] ({time_tag}) Nota de veu:")
                contents.append(ref)
            else:
                contents.append(f"[{idx}] ({time_tag}) Text: {item['content']}")

        response = generate_content_with_retry(
            lambda: client.models.generate_content(
                model=GEMINI_MODEL,
                contents=contents,
                config=types.GenerateContentConfig(
                    response_mime_type="application/json",
                    response_schema=DailyJournalEntry,
                    temperature=0.25,
                ),
            )
        )

        if response.parsed is None:
            raise ValueError("Gemini no ha retornat un JSON vàlid per a DailyJournalEntry.")
        return response.parsed

    finally:
        for ref in uploaded_refs:
            try:
                client.files.delete(name=ref.name)
            except Exception:
                pass
        for path in local_audio_paths:
            try:
                if os.path.exists(path):
                    os.remove(path)
            except Exception:
                pass
