import asyncio
import json
import logging
import re
import textwrap
from collections import OrderedDict
from hashlib import sha256
from pathlib import Path
from threading import Lock

from app.core.normalize import name_key
from app.services.recipe_translations import INGREDIENTS, SEARCH_TERMS, TITLES, reviewed_instructions

log = logging.getLogger(__name__)
CYRILLIC = re.compile(r"[А-Яа-яЁё]")
NUMBERS = re.compile(r"\d+(?:[.,]\d+)?")
MEASURES = {"g": "grams", "ml": "millilitres", "tbsp": "tablespoons", "tsp": "teaspoons"}
DISPLAY_MEASURES = {
    "cup": "стак.", "tablespoon": "ст. л.", "tbsp": "ст. л.", "tbls": "ст. л.",
    "tblsp": "ст. л.", "tbs": "ст. л.", "teaspoon": "ч. л.", "tsp": "ч. л.",
    "g": "г", "gram": "г", "kg": "кг", "ml": "мл", "millilitre": "мл", "l": "л", "litre": "л",
    "oz": "унц.", "ounce": "унц.", "lb": "фунт.", "pound": "фунт.",
}
MEASURE_WORD = re.compile(r"(?<=\d|[¼½¾⅓⅔])\s*([a-z]+)\b", re.I)


def cooking_text(value):
    value = re.sub(r"(\d)\s*°\s*([CF])\b", lambda m: m[1] + (
        " degrees Celsius" if m[2] == "C" else " degrees Fahrenheit"
    ), value)
    value = re.sub(r"(\d)\s*(g|ml|tbsp|tsp)\b", lambda m: m[1] + " " + MEASURES[m[2]], value)
    value = re.sub(r"\bbatter\b", "liquid dough", value, flags=re.I)
    value = re.sub(r"\bbaking powder\b", "baking leavening powder", value, flags=re.I)
    value = re.sub(r"\bdeep[ -]fry\b", "fry in hot oil", value, flags=re.I)
    value = re.sub(r"\bsaran wrap\b", "plastic food wrap", value, flags=re.I)
    return re.sub(r"\bwhisk\b", lambda m: "Beat" if m[0][0].isupper() else "beat", value)


def keep_numbers(original, translation):
    source = sorted(number.replace(",", ".") for number in NUMBERS.findall(original))
    target = sorted(number.replace(",", ".") for number in NUMBERS.findall(translation))
    return translation if not source or source == target else original


def recipe_steps(recipe):
    instructions = recipe.get("instructions") or []
    return instructions if isinstance(instructions, list) else [
        line.strip() for line in instructions.splitlines() if line.strip()
    ]


def has_steps(steps):
    return bool(steps and (len(steps) > 1 or name_key(steps[0]) != "make and enjoy"))


def step_revision(original, reviewed):
    # Bump the version when the pinned model or its translation rules change.
    payload = json.dumps(["en-ru-v1", original, reviewed], ensure_ascii=False, separators=(",", ":"))
    return sha256(payload.encode()).hexdigest()


def localize_measure(value):
    if not value:
        return value
    if label := {"to taste": "по вкусу", "to serve": "для подачи", "to garnish": "для украшения",
                 "for frying": "для жарки", "for deep frying": "для фритюра"}.get(value.casefold()):
        return label

    def translate_unit(match):
        word = match[1].lower()
        unit = DISPLAY_MEASURES.get(word) or DISPLAY_MEASURES.get(word.removesuffix("s"))
        return " " + unit if unit else match[0]

    return MEASURE_WORD.sub(translate_unit, value)


class Translator:
    def __init__(self, model_dir):
        self.model_dir = Path(model_dir)
        self.models = {}
        self.cache = OrderedDict()
        self.lock = Lock()

    def load(self, direction):
        if direction in self.models:
            return self.models[direction]
        path = self.model_dir / direction
        try:
            import ctranslate2
            import sentencepiece

            opus = (path / "source.spm").is_file()
            model = ctranslate2.Translator(str(path if opus else path / "model"), device="cpu", inter_threads=1, intra_threads=2)
            source = sentencepiece.SentencePieceProcessor(model_file=str(path / ("source.spm" if opus else "sentencepiece.model")))
            target = sentencepiece.SentencePieceProcessor(model_file=str(path / "target.spm")) if opus else source
            meta = {} if opus else json.loads((path / "metadata.json").read_text(encoding="utf-8"))
            loaded = model, source, target, meta.get("target_prefix", ""), opus
        except (ImportError, OSError, RuntimeError, ValueError) as exc:
            log.warning("Recipe translation %s unavailable: %s", direction, exc)
            loaded = None
        self.models[direction] = loaded
        return loaded

    def translate(self, values, direction):
        with self.lock:
            cached = {}
            unique = list(dict.fromkeys(value for value in values if value))
            missing = []
            for value in unique:
                if direction == "en_ru" and CYRILLIC.search(value):
                    cached[value] = value
                elif (direction, value) in self.cache:
                    self.cache.move_to_end((direction, value))
                    cached[value] = self.cache[(direction, value)]
                else:
                    missing.append(value)
            if missing and (loaded := self.load(direction)):
                model, source, target, prefix, add_eos = loaded
                pieces = [
                    [chunk for line in value.splitlines() for sentence in re.split(r"(?<=[.!?])\s+", line)
                     for chunk in textwrap.wrap(sentence, width=500, break_long_words=False, break_on_hyphens=False)]
                    for value in missing
                ]
                chunks = [chunk for group in pieces for chunk in group]
                inputs = [cooking_text(chunk) for chunk in chunks] if direction == "en_ru" else chunks
                try:
                    results = model.translate_batch(
                        source.encode(inputs, out_type=str, add_eos=add_eos),
                        target_prefix=[[prefix]] * len(chunks) if prefix else None,
                        max_batch_size=256, batch_type="tokens", beam_size=4, replace_unknowns=True,
                        repetition_penalty=1.15, no_repeat_ngram_size=4,
                    ) if chunks else []
                except (RuntimeError, ValueError):
                    log.exception("Unable to translate recipe text")
                    results = []
                if len(results) == len(chunks):
                    translated = iter(
                        keep_numbers(chunk, target.decode(result.hypotheses[0]).removeprefix(prefix).strip())
                        for chunk, result in zip(chunks, results)
                    )
                    for value, group in zip(missing, pieces):
                        localized = " ".join(next(translated) for _ in group).strip()
                        cached[value] = localized or value
                        self.cache[(direction, value)] = cached[value]
                    while len(self.cache) > 1400:
                        self.cache.popitem(last=False)
            return [cached.get(value, value) for value in values]

    async def search_term(self, query):
        if not query or not CYRILLIC.search(query):
            return query
        if term := SEARCH_TERMS.get(name_key(query)):
            return term
        translated, = await asyncio.to_thread(self.translate, [query], "ru_en")
        return translated

    async def recipes(self, items, detail=False, store=None):
        names = [TITLES.get(name_key(recipe["name"])) for recipe in items]
        texts = [recipe["name"] for known, recipe in zip(names, items) if not known]
        originals = [recipe_steps(recipe) for recipe in items] if detail else [[] for _ in items]
        reviewed = [reviewed_instructions(recipe, steps) for recipe, steps in zip(items, originals)]
        revisions = {recipe["id"]: step_revision(steps, manual)
                     for recipe, steps, manual in zip(items, originals, reviewed)
                     if store is not None and recipe.get("id") and has_steps(steps)}
        stored = await store.translated_steps(revisions) if revisions else {}
        if detail:
            for recipe, steps, manual in zip(items, originals, reviewed):
                if manual is None and has_steps(steps):
                    known = stored.get(recipe.get("id"), {})
                    texts.extend(step for i, step in enumerate(steps) if str(i) not in known)
                texts.extend(row["name"] for row in recipe.get("ingredients", []) if name_key(row["name"]) not in INGREDIENTS)
        texts = list(dict.fromkeys(texts))
        translated = dict(zip(texts, await asyncio.to_thread(self.translate, texts, "en_ru"))) if texts else {}
        names = [known or translated[recipe["name"]] for known, recipe in zip(names, items)]
        output = []
        updates = {}
        for name, recipe, original_steps, reviewed_steps in zip(names, items, originals, reviewed):
            result = {**recipe, "name": name, "original_name": recipe["name"]}
            if detail:
                instructions = recipe.get("instructions") or []
                recipe_id = recipe.get("id")
                known = stored.get(recipe_id, {})
                if reviewed_steps is not None:
                    steps = [known.get(str(i), step) for i, step in enumerate(reviewed_steps)]
                else:
                    steps = [known[str(i)] if str(i) in known else translated[step]
                             for i, step in enumerate(original_steps)] if has_steps(original_steps) else []
                if recipe_id in revisions:
                    # A missing model or a failed translation can return the original English.
                    # Save successful steps so only the missing ones need another attempt.
                    additions = {str(i): step for i, step in enumerate(steps) if str(i) not in known
                                 and (reviewed_steps is not None or step != original_steps[i])}
                    if additions:
                        updates[recipe_id] = {"id": recipe_id, "revision": revisions[recipe_id], "steps": additions}
                result["instructions"] = steps if isinstance(instructions, list) else "\n".join(steps)
                result["original_instructions"] = instructions
                result["instruction_steps"] = steps
                result["original_instruction_steps"] = original_steps
                if not steps or steps == original_steps:
                    result["translation_status"] = "original"
                elif reviewed_steps is not None:
                    result["translation_status"] = "reviewed"
                elif any(source == localized for source, localized in zip(original_steps, steps)):
                    result["translation_status"] = "partial"
                else:
                    result["translation_status"] = "machine"
                result["ingredients"] = [
                    {
                        **row, "name": INGREDIENTS.get(name_key(row["name"])) or translated[row["name"]],
                        "original_name": row.get("original_name", row["name"]),
                        **({"quantity": localize_measure(row.get("original_quantity") or row.get("quantity")),
                            "original_quantity": row.get("original_quantity") or row.get("quantity")}
                           if "quantity" in row or "original_quantity" in row else {}),
                    }
                    for row in recipe.get("ingredients", [])
                ]
            output.append(result)
        if updates:
            await store.save_translated_steps(list(updates.values()))
        return output
