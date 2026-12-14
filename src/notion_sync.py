import json
import os
from collections import defaultdict
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo
import requests
from notion_client import Client
from src.config import (
    CONTEXT_JSON_PATH,
    NOTION_API_KEY,
    NOTION_DAILY_DB_ID,
    NOTION_GOALS_DB_ID,
    NOTION_MONTHLY_DB_ID,
    NOTION_WEEKLY_DB_ID,
)

notion = Client(auth=NOTION_API_KEY)
MADRID_TZ = ZoneInfo("Europe/Madrid")
NOTION_VERSION = "2022-06-28"

DIES_CATALA = [
    "Dilluns", "Dimarts", "Dimecres", "Dijous", "Divendres", "Dissabte", "Diumenge"
]
MESOS_CATALA = [
    "Gener", "Febrer", "Març", "Abril", "Maig", "Juny",
    "Juliol", "Agost", "Setembre", "Octubre", "Novembre", "Desembre",
]


def _notion_headers() -> dict:
    return {
        "Authorization": f"Bearer {NOTION_API_KEY}",
        "Notion-Version": NOTION_VERSION,
        "Content-Type": "application/json",
    }


def _query_database(database_id: str, payload: dict) -> list[dict]:
    url = f"https://api.notion.com/v1/databases/{database_id}/query"
    results = []
    body = dict(payload)

    while True:
        res = requests.post(url, headers=_notion_headers(), json=body, timeout=30)
        res.raise_for_status()
        data = res.json()
        results.extend(data.get("results", []))
        if not data.get("has_more"):
            break
        body["start_cursor"] = data["next_cursor"]

    return results


def _get_page_sections(page_id: str) -> dict[str, str]:
    """Llegeix el cos d'una pàgina de Notion agrupat per encapçalaments heading_2."""
    url = f"https://api.notion.com/v1/blocks/{page_id}/children"
    res = requests.get(url, headers=_notion_headers(), params={"page_size": 100}, timeout=30)
    res.raise_for_status()

    sections: dict[str, list[str]] = defaultdict(list)
    current_heading = "General"

    for block in res.json().get("results", []):
        btype = block.get("type")
        if btype == "heading_2":
            text = "".join(
                t.get("plain_text", "") for t in block["heading_2"].get("rich_text", [])
            ).strip()
            if text:
                current_heading = text
        elif btype in ("paragraph", "bulleted_list_item", "numbered_list_item"):
            text = "".join(
                t.get("plain_text", "") for t in block[btype].get("rich_text", [])
            ).strip()
            if text:
                sections[current_heading].append(text)

    return {k: "\n".join(v) for k, v in sections.items()}


def _build_rich_text(text: str) -> list:
    """Divideix qualsevol text en fragments de 2.000 caràcters per evitar límits de Notion."""
    if not text:
        return [{"type": "text", "text": {"content": ""}}]
    chunks = [text[i : i + 2000] for i in range(0, len(text), 2000)]
    return [{"type": "text", "text": {"content": chunk}} for chunk in chunks]


def _build_paragraph_blocks(text: str) -> list[dict]:
    paragraphs = [p.strip() for p in (text or "").split("\n\n") if p.strip()]
    if not paragraphs:
        paragraphs = ["Sense contingut."]
    return [
        {
            "object": "block",
            "type": "paragraph",
            "paragraph": {"rich_text": _build_rich_text(p)},
        }
        for p in paragraphs
    ]


def _heading_block(title: str) -> dict:
    return {
        "object": "block",
        "type": "heading_2",
        "heading_2": {"rich_text": [{"type": "text", "text": {"content": title}}]},
    }


def _sanitize_tags(tags: list[str]) -> list[dict]:
    seen = set()
    clean = []
    for raw in tags or []:
        tag = raw.replace(",", "").strip()[:100]
        if tag and tag.lower() not in seen:
            seen.add(tag.lower())
            clean.append({"name": tag})
    return clean


def _find_daily_entry_by_date(iso_date: str) -> str | None:
    pages = _query_database(
        NOTION_DAILY_DB_ID,
        {
            "filter": {"property": "Data", "date": {"equals": iso_date}},
            "page_size": 1,
        },
    )
    if pages:
        return pages[0].get("url")
    return None


def create_daily_entry(data, message_timestamp: int | None = None, allow_duplicate: bool = False):
    ref_dt = (
        datetime.fromtimestamp(message_timestamp, tz=MADRID_TZ)
        if message_timestamp
        else datetime.now(MADRID_TZ)
    )

    # Fins a les 08:00 h correspon a la jornada anterior
    entry_date = ref_dt - timedelta(days=1) if ref_dt.hour < 8 else ref_dt

    nom_dia = DIES_CATALA[entry_date.weekday()]
    title_str = f"{entry_date.strftime('%d/%m/%Y')} - {nom_dia}"
    iso_date = entry_date.strftime("%Y-%m-%d")

    if not allow_duplicate:
        existing_url = _find_daily_entry_by_date(iso_date)
        if existing_url:
            return existing_url, True

    children = [
        _heading_block("Compromís per a demà"),
        *_build_paragraph_blocks(getattr(data, "tomorrow_commitment", "")),
        _heading_block("Feedback i pla d'acció"),
        *_build_paragraph_blocks(data.actionable_feedback),
        _heading_block("Transcripció íntegra"),
        *_build_paragraph_blocks(data.full_transcription),
    ]

    new_page = notion.pages.create(
        parent={"database_id": NOTION_DAILY_DB_ID},
        properties={
            "Nom": {"title": [{"text": {"content": title_str}}]},
            "Data": {"date": {"start": iso_date}},
            "Victòria del dia": {"rich_text": _build_rich_text(data.daily_win)},
            "Resum breu": {"rich_text": _build_rich_text(data.summary)},
            "Estat d'ànim": {"number": data.mood},
            "Energia": {"number": data.energy},
            "Alarma a la 1a": {"checkbox": data.no_snooze},
            "Llit fet": {"checkbox": data.bed_made},
            "Etiquetes": {"multi_select": _sanitize_tags(data.tags)},
        },
        children=children[:100],
    )
    return new_page.get("url"), False


def get_latest_daily_entry_for_prompt() -> dict | None:
    """Recupera l'última entrada registrada i el compromís per a avui (memòria activa)."""
    pages = _query_database(
        NOTION_DAILY_DB_ID,
        {
            "sorts": [{"property": "Data", "direction": "descending"}],
            "page_size": 1,
        },
    )
    if not pages:
        return None

    page = pages[0]
    props = page.get("properties", {})
    entry_date = (
        props["Data"]["date"]["start"]
        if props.get("Data", {}).get("date")
        else "Sense data"
    )
    summary = "".join(
        t.get("plain_text", "")
        for t in props.get("Resum breu", {}).get("rich_text", [])
    )
    win = "".join(
        t.get("plain_text", "")
        for t in props.get("Victòria del dia", {}).get("rich_text", [])
    )

    sections = _get_page_sections(page["id"])
    commitment = (
        sections.get("Compromís per a demà")
        or sections.get("Pla de millora per a demà")
        or sections.get("Feedback i pla d'acció")
        or ""
    )

    return {
        "date": entry_date,
        "summary": summary,
        "daily_win": win,
        "commitment": commitment,
    }


def _format_days_left(deadline_str: str | None, today: date) -> str:
    if not deadline_str:
        return "Sense data límit"
    try:
        target = date.fromisoformat(deadline_str[:10])
    except ValueError:
        return f"Data: {deadline_str}"

    delta = (target - today).days
    formatted = target.strftime("%d/%m/%Y")
    if delta > 1:
        return f"Data límit: {formatted} (Falten {delta} dies)"
    if delta == 1:
        return f"Data límit: {formatted} (És DEMÀ)"
    if delta == 0:
        return f"Data límit: {formatted} (És AVUI)"
    return f"Data límit: {formatted} (Vençut fa {abs(delta)} dies)"


def get_active_goals_context() -> str:
    """
    Llegeix 'Objectius Actius' de Notion (si NOTION_GOALS_DB_ID està definit)
    o de context.json, i calcula el compte enrere exacte en Python.
    """
    today = datetime.now(MADRID_TZ).date()
    lines = []

    if NOTION_GOALS_DB_ID:
        try:
            pages = _query_database(
                NOTION_GOALS_DB_ID,
                {
                    "filter": {"property": "Actiu", "checkbox": {"equals": True}},
                    "sorts": [{"property": "Data límit", "direction": "ascending"}],
                    "page_size": 50,
                },
            )
            for page in pages:
                props = page.get("properties", {})
                title = "".join(
                    t.get("plain_text", "")
                    for t in props.get("Objectiu", {}).get("title", [])
                ).strip()
                if not title:
                    continue
                cat_obj = props.get("Categoria", {}).get("select")
                category = cat_obj["name"] if cat_obj else "General"
                date_obj = props.get("Data límit", {}).get("date")
                deadline = date_obj["start"] if date_obj else None
                notes = "".join(
                    t.get("plain_text", "")
                    for t in props.get("Notes", {}).get("rich_text", [])
                ).strip()
                time_info = _format_days_left(deadline, today)
                note_part = f" | Notes: {notes}" if notes else ""
                lines.append(f"- [{category}] {title} | {time_info}{note_part}")
            return "\n".join(lines)
        except Exception as e:
            print(f"Avís llegint Objectius Actius de Notion: {e}")

    if os.path.exists(CONTEXT_JSON_PATH):
        try:
            with open(CONTEXT_JSON_PATH, "r", encoding="utf-8") as f:
                data = json.load(f)
            for item in data.get("objectius", []):
                if not item.get("actiu", True):
                    continue
                title = item.get("objectiu", "").strip()
                if not title:
                    continue
                category = item.get("categoria", "General")
                time_info = _format_days_left(item.get("data_limit"), today)
                notes = item.get("notes", "").strip()
                note_part = f" | Notes: {notes}" if notes else ""
                lines.append(f"- [{category}] {title} | {time_info}{note_part}")
        except Exception as e:
            print(f"Avís llegint {CONTEXT_JSON_PATH}: {e}")

    return "\n".join(lines)


def _extract_daily_row(page: dict) -> dict:
    props = page.get("properties", {})
    entry_date = (
        props["Data"]["date"]["start"]
        if props.get("Data", {}).get("date")
        else None
    )
    summary = "".join(
        t.get("plain_text", "")
        for t in props.get("Resum breu", {}).get("rich_text", [])
    )
    win = "".join(
        t.get("plain_text", "")
        for t in props.get("Victòria del dia", {}).get("rich_text", [])
    )
    mood = props.get("Estat d'ànim", {}).get("number")
    energy = props.get("Energia", {}).get("number")
    no_snooze = props.get("Alarma a la 1a", {}).get("checkbox", False)
    bed_made = props.get("Llit fet", {}).get("checkbox", False)
    tags = [t["name"] for t in props.get("Etiquetes", {}).get("multi_select", [])]

    return {
        "date": entry_date,
        "summary": summary,
        "win": win,
        "mood": mood,
        "energy": energy,
        "no_snooze": no_snooze,
        "bed_made": bed_made,
        "tags": tags,
    }


def get_last_7_days_entries() -> dict:
    today = datetime.now(MADRID_TZ).date()
    start_date = (today - timedelta(days=6)).isoformat()
    end_date = today.isoformat()

    pages = _query_database(
        NOTION_DAILY_DB_ID,
        {
            "filter": {"property": "Data", "date": {"on_or_after": start_date}},
            "sorts": [{"property": "Data", "direction": "descending"}],
            "page_size": 20,
        },
    )

    entries_text = []
    alarm_fails = 0
    bed_fails = 0
    days_with_any_fail = 0
    moods = []
    energies = []

    for page in pages:
        try:
            row = _extract_daily_row(page)
            if not row["no_snooze"]:
                alarm_fails += 1
            if not row["bed_made"]:
                bed_fails += 1
            if not row["no_snooze"] or not row["bed_made"]:
                days_with_any_fail += 1
            if isinstance(row["mood"], (int, float)):
                moods.append(row["mood"])
            if isinstance(row["energy"], (int, float)):
                energies.append(row["energy"])

            tags_str = ", ".join(row["tags"]) if row["tags"] else "Cap"
            entries_text.append(
                f"Data: {row['date'] or 'Sense data'} | Ànim: {row['mood']}/5 | "
                f"Energia: {row['energy']}/5 | Alarma 1a: {'Sí' if row['no_snooze'] else 'FALLAT'} | "
                f"Llit fet: {'Sí' if row['bed_made'] else 'FALLAT'} | Etiquetes: {tags_str} | "
                f"Resum: {row['summary']} | Victòria: {row['win']}"
            )
        except Exception as e:
            print(f"Avís llegint entrada diària: {e}")

    total_days = len(entries_text)
    return {
        "text": "\n".join(entries_text),
        "start_date": start_date,
        "end_date": end_date,
        "total_days": total_days,
        "missed_days": max(0, 7 - total_days),
        "alarm_fails": alarm_fails,
        "bed_fails": bed_fails,
        "days_with_any_fail": days_with_any_fail,
        "avg_mood": round(sum(moods) / len(moods), 2) if moods else None,
        "avg_energy": round(sum(energies) / len(energies), 2) if energies else None,
    }


def create_weekly_review_entry(
    synthesis_text: str,
    week_title: str,
    habit_summary: str,
    key_actions_text: str | None = None,
    start_date: str | None = None,
    end_date: str | None = None,
) -> str:
    today_iso = datetime.now(MADRID_TZ).strftime("%Y-%m-%d")
    date_prop = {"start": start_date or today_iso}
    if end_date:
        date_prop["end"] = end_date

    new_page = notion.pages.create(
        parent={"database_id": NOTION_WEEKLY_DB_ID},
        properties={
            "Setmana": {"title": [{"text": {"content": week_title}}]},
            "Rang de dates": {"date": date_prop},
            "Patró detectat": {"rich_text": _build_rich_text(habit_summary)},
            "Accions Clau": {
                "rich_text": _build_rich_text(key_actions_text or synthesis_text)
            },
        },
        children=[
            _heading_block("Informe setmanal complet"),
            *_build_paragraph_blocks(synthesis_text),
        ][:100],
    )
    return new_page.get("url")


def get_previous_month_data() -> dict:
    """
    Llegeix les revisions setmanals i les entrades diàries del mes anterior
    per obtenir percentatges reals d'hàbits, millor/pitjor setmana i patrons repetits.
    """
    today = datetime.now(MADRID_TZ).date()
    first_of_this_month = today.replace(day=1)
    last_of_prev_month = first_of_this_month - timedelta(days=1)
    first_of_prev_month = last_of_prev_month.replace(day=1)

    start_iso = first_of_prev_month.isoformat()
    end_iso = last_of_prev_month.isoformat()
    month_label = f"{MESOS_CATALA[first_of_prev_month.month - 1]} {first_of_prev_month.year}"

    # 1. Revisions setmanals del mes anterior
    weekly_pages = _query_database(
        NOTION_WEEKLY_DB_ID,
        {
            "filter": {
                "and": [
                    {"property": "Rang de dates", "date": {"on_or_after": start_iso}},
                    {"property": "Rang de dates", "date": {"on_or_before": end_iso}},
                ]
            },
            "sorts": [{"property": "Rang de dates", "direction": "ascending"}],
            "page_size": 10,
        },
    )

    weekly_summaries = []
    for page in weekly_pages:
        props = page.get("properties", {})
        title = "".join(
            t.get("plain_text", "") for t in props.get("Setmana", {}).get("title", [])
        )
        if title.lower().startswith("tancament mensual"):
            continue
        pattern = "".join(
            t.get("plain_text", "")
            for t in props.get("Patró detectat", {}).get("rich_text", [])
        )
        actions = "".join(
            t.get("plain_text", "")
            for t in props.get("Accions Clau", {}).get("rich_text", [])
        )
        sections = _get_page_sections(page["id"])
        body_text = "\n".join(sections.values())
        weekly_summaries.append(
            f"--- {title} ---\nResum hàbits: {pattern}\nAccions clau: {actions}\nDetall: {body_text}"
        )

    # 2. Entrades diàries del mes anterior per a evolució d'hàbits en %
    daily_pages = _query_database(
        NOTION_DAILY_DB_ID,
        {
            "filter": {
                "and": [
                    {"property": "Data", "date": {"on_or_after": start_iso}},
                    {"property": "Data", "date": {"on_or_before": end_iso}},
                ]
            },
            "sorts": [{"property": "Data", "direction": "ascending"}],
            "page_size": 50,
        },
    )

    by_week: dict[tuple[int, int], list[dict]] = defaultdict(list)
    all_rows = []
    for page in daily_pages:
        row = _extract_daily_row(page)
        if not row["date"]:
            continue
        d = date.fromisoformat(row["date"][:10])
        iso = d.isocalendar()
        by_week[(iso.year, iso.week)].append(row)
        all_rows.append(row)

    weekly_metrics_lines = []
    week_scores = []
    for (iso_year, iso_week), rows in sorted(by_week.items()):
        n = len(rows)
        alarm_pct = round(100 * sum(1 for r in rows if r["no_snooze"]) / n, 1)
        bed_pct = round(100 * sum(1 for r in rows if r["bed_made"]) / n, 1)
        moods = [r["mood"] for r in rows if isinstance(r["mood"], (int, float))]
        energies = [r["energy"] for r in rows if isinstance(r["energy"], (int, float))]
        avg_mood = round(sum(moods) / len(moods), 2) if moods else 0
        avg_energy = round(sum(energies) / len(energies), 2) if energies else 0

        score = (alarm_pct + bed_pct) / 2 + (avg_mood + avg_energy) * 5
        label = f"Setmana {iso_week} ({iso_year})"
        week_scores.append((score, label))
        weekly_metrics_lines.append(
            f"- {label} ({n} dies registrats): Alarma 1a: {alarm_pct}% | "
            f"Llit fet: {bed_pct}% | Ànim mitjà: {avg_mood}/5 | Energia mitjana: {avg_energy}/5"
        )

    days_in_month = last_of_prev_month.day
    registered = len(all_rows)
    total_alarm_pct = (
        round(100 * sum(1 for r in all_rows if r["no_snooze"]) / registered, 1)
        if registered
        else 0.0
    )
    total_bed_pct = (
        round(100 * sum(1 for r in all_rows if r["bed_made"]) / registered, 1)
        if registered
        else 0.0
    )

    best_week = max(week_scores, key=lambda x: x[0])[1] if week_scores else "N/D"
    worst_week = min(week_scores, key=lambda x: x[0])[1] if week_scores else "N/D"

    return {
        "month_label": month_label,
        "start_date": start_iso,
        "end_date": end_iso,
        "days_in_month": days_in_month,
        "registered_days": registered,
        "consistency_pct": round(100 * registered / days_in_month, 1),
        "total_alarm_pct": total_alarm_pct,
        "total_bed_pct": total_bed_pct,
        "best_week": best_week,
        "worst_week": worst_week,
        "weekly_metrics_text": "\n".join(weekly_metrics_lines),
        "weekly_reviews_text": "\n\n".join(weekly_summaries),
    }


def create_monthly_review_entry(
    report_text: str,
    structural_changes: str,
    month_label: str,
    summary_line: str,
    start_date: str,
    end_date: str,
) -> str:
    target_db = NOTION_MONTHLY_DB_ID or NOTION_WEEKLY_DB_ID
    title = f"Tancament Mensual - {month_label}"

    new_page = notion.pages.create(
        parent={"database_id": target_db},
        properties={
            "Setmana": {"title": [{"text": {"content": title}}]},
            "Rang de dates": {"date": {"start": start_date, "end": end_date}},
            "Patró detectat": {"rich_text": _build_rich_text(summary_line)},
            "Accions Clau": {"rich_text": _build_rich_text(structural_changes)},
        },
        children=[
            _heading_block(f"Fotografia Macro - {month_label}"),
            *_build_paragraph_blocks(report_text),
        ][:100],
    )
    return new_page.get("url")
