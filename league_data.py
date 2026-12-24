"""Approved league codes for the free Football-Data results and Radar fixtures."""
from dataclasses import dataclass
import re


@dataclass(frozen=True)
class League:
    label: str
    sport: str


LEAGUES = {
    "E0": League("Premier League (Anglia)", "soccer_epl"),
    "E1": League("Championship (Anglia)", "soccer_efl_champ"),
    "D1": League("Bundesliga (Németország)", "soccer_germany_bundesliga"),
    "D2": League("2. Bundesliga (Németország)", "soccer_germany_bundesliga2"),
    "I1": League("Serie A (Olaszország)", "soccer_italy_serie_a"),
    "I2": League("Serie B (Olaszország)", "soccer_italy_serie_b"),
    "SP1": League("La Liga (Spanyolország)", "soccer_spain_la_liga"),
    "SP2": League("Segunda División (Spanyolország)", "soccer_spain_segunda_division"),
    "F1": League("Ligue 1 (Franciaország)", "soccer_france_ligue_one"),
    "F2": League("Ligue 2 (Franciaország)", "soccer_france_ligue_two"),
    "N1": League("Eredivisie (Hollandia)", "soccer_netherlands_eredivisie"),
    "P1": League("Primeira Liga (Portugália)", "soccer_portugal_primeira_liga"),
    "T1": League("Süper Lig (Törökország)", "soccer_turkey_super_league"),
}
SPORT_TO_LEAGUE = {league.sport: code for code, league in LEAGUES.items()}


def source_url(season_code, league="E0"):
    if league not in LEAGUES:
        raise ValueError("Ismeretlen bajnokság.")
    if not isinstance(season_code, str) or not re.fullmatch(r"[0-9]{4}", season_code):
        raise ValueError("Érvénytelen idénykód.")
    if int(season_code[2:]) != (int(season_code[:2]) + 1) % 100:
        raise ValueError("Érvénytelen idénykód.")
    return f"https://www.football-data.co.uk/mmz4281/{season_code}/{league}.csv"
