"""Donnees embarquees dans les appels MCP ; aucun acces aux fichiers locaux."""

import csv
import difflib
import io
import json
import re

from .api import DataError


# Seule l'ecriture decimale ordinaire devient un nombre. Un zero en tete
# ("007", un code postal) reste du texte, comme "1_000", "nan" ou "inf".
ENTIER = re.compile(r"-?(0|[1-9][0-9]*)")
DECIMAL = re.compile(r"-?(0|[1-9][0-9]*)?\.[0-9]+([eE][-+]?[0-9]+)?")


def _value(value):
    if value is None or not value.strip():
        return None
    brut = value.strip()
    if ENTIER.fullmatch(brut):
        return int(brut)
    if DECIMAL.fullmatch(brut):
        return float(brut)
    return value


# Bornes posees avant et pendant la lecture, pas apres : un CSV d'une colonne
# de 4 Mio fait 1,4 million de dictionnaires et 400 Mio de memoire, refuses
# ensuite par l'API. MAX_LIGNES suit la limite d'une requete de l'API
# (rowsPerRequest), MAX_COLONNES laisse a l'API le refus par plan.
MAX_LIGNES = 50_000
MAX_COLONNES = 1_000
MAX_CELLULES = 2_000_000


def _trop_de_lignes(quoi, n):
    return DataError(f"{quoi}: more than {MAX_LIGNES} rows ({n}). Split the data into smaller requests.")


def normaliser(source, *, quoi="data") -> list[dict]:
    if isinstance(source, str):
        text = source.lstrip("\ufeff").strip()
        if text.startswith(("[", "{")):
            # Chaque objet ouvre une accolade : au-dela, le texte decrit
            # forcement trop de lignes et n'est pas decode.
            if text.count("{") > 4 * MAX_LIGNES:
                raise _trop_de_lignes(quoi, "too many objects")
            try:
                source = json.loads(text)
            except ValueError as exc:
                raise DataError(f"{quoi}: invalid JSON content.") from exc
            if isinstance(source, list) and len(source) > MAX_LIGNES:
                raise _trop_de_lignes(quoi, len(source))
        else:
            if "\n" not in text:
                raise DataError(f"{quoi}: pass CSV content with a header and data rows, not a file path.")
            try:
                dialect = csv.Sniffer().sniff(text[:4096], delimiters=",;\t|")
            except csv.Error:
                dialect = csv.excel
            try:
                reader = csv.DictReader(io.StringIO(text), dialect=dialect, strict=True)
                names = reader.fieldnames or []
                if not names or any(not name.strip() for name in names) or len(set(names)) != len(names):
                    raise DataError(f"{quoi}: CSV headers must be unique and non-empty.")
                if len(names) > MAX_COLONNES:
                    raise DataError(f"{quoi}: more than {MAX_COLONNES} columns ({len(names)}).")
                max_lignes = min(MAX_LIGNES, MAX_CELLULES // len(names))
                source = []
                for row in reader:
                    if None in row:
                        raise DataError(f"{quoi}: CSV row has more values than the header.")
                    if len(source) >= max_lignes:
                        raise DataError(f"{quoi}: more than {max_lignes} rows of {len(names)} columns. "
                                        "Split the data into smaller requests.")
                    source.append({key: _value(value) for key, value in row.items()})
            except csv.Error as exc:
                raise DataError(f"{quoi}: invalid CSV content.") from exc
    if isinstance(source, dict):
        source = [source]
    if not isinstance(source, list) or not source or not all(isinstance(row, dict) for row in source):
        raise DataError(f"{quoi}: provide a non-empty JSON array of objects or CSV content.")
    try:
        json.dumps(source, allow_nan=False)
    except (ValueError, TypeError) as exc:
        raise DataError(f"{quoi}: values must be JSON serializable, without NaN or infinity.") from exc
    return source


def colonnes(rows: list[dict]) -> list[str]:
    return list(dict.fromkeys(key for row in rows for key in row))


def colonne_presente(rows, name, role="target"):
    names = colonnes(rows)
    if name not in names:
        close = difflib.get_close_matches(name, names, n=1, cutoff=0.6)
        hint = f" Did you mean {close[0]!r}?" if close else ""
        raise DataError(f"The {role} column {name!r} is missing. Columns found: {', '.join(names)}.{hint}")
    if all(row.get(name) is None for row in rows):
        raise DataError(f"The {role} column {name!r} is empty.")


# Meme seuil que l'API (config.validation.minRowsError) : refuser ici evite un
# aller-retour qui finirait en VALIDATION_FAILED.
MIN_LIGNES_ENTRAINEMENT = 100


def entrainement(rows, target):
    if len(rows) < MIN_LIGNES_ENTRAINEMENT:
        raise DataError(f"Training needs at least {MIN_LIGNES_ENTRAINEMENT} rows, {len(rows)} provided.")
    colonne_presente(rows, target)
    if sum(row.get(target) is not None for row in rows) < MIN_LIGNES_ENTRAINEMENT:
        raise DataError(f"Training needs at least {MIN_LIGNES_ENTRAINEMENT} rows with an observed target.")
    values = [row.get(target) for row in rows if row.get(target) is not None]
    if all(value == values[0] for value in values):
        raise DataError(f"The target {target!r} takes a single value; there is nothing to learn.")


def previsions(rows, target, horizon, timestamp):
    if horizon < 1:
        raise DataError(f"The horizon must be at least 1, got {horizon}.")
    colonne_presente(rows, target)
    if timestamp:
        colonne_presente(rows, timestamp, "timestamp")
    if len(rows) < horizon:
        raise DataError(f"The series has {len(rows)} points for a horizon of {horizon}; provide more history.")


def verites(rows):
    for row in rows:
        if "actual" not in row:
            raise DataError("Each outcome needs 'actual', the observed value.")
        if not isinstance(row.get("features"), dict) or not row["features"]:
            raise DataError("Each outcome needs 'features' as a non-empty object; 'request_id' is optional correlation metadata.")
