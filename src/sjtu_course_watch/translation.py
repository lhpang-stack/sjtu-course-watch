"""CPU-only local translation. No network client or credential access."""
from __future__ import annotations
from collections import OrderedDict
import os
from pathlib import Path
import re
import sys
import threading

from .platform_paths import resource_directory

HAN = re.compile(r"[\u3400-\u9fff]")
CODE = re.compile(r"([A-Za-z][A-Za-z0-9_.-]*\d[A-Za-z0-9_.-]*|(?<![A-Za-z])[IVX]+(?![A-Za-z])|\d+(?:[./-]\d+)*|\s*[·•]\s*|[()（）{}])")


class OfflineTranslator:
    def __init__(self, models=None):
        self.models = Path(models or os.environ.get("SJTU_TRANSLATION_MODELS") or resource_directory() / "models")
        self.lock = threading.RLock()
        self.engines = {}
        self.cache = OrderedDict()

    @property
    def available(self):
        return all((self.models / pair / "model/model.bin").is_file() and
                   (self.models / pair / "sentencepiece.model").is_file() for pair in ["zh_en", "en_fr"])

    def _engine(self, pair):
        if pair not in self.engines:
            import ctranslate2
            import sentencepiece
            path = self.models / pair
            # Native narrow-path readers on Windows cannot reliably open a
            # model inside a Chinese-named extraction directory. Python reads
            # Unicode paths and passes the exact original model bytes instead.
            options = {}
            if sys.platform == 'win32':
                options['files'] = {file.name: file.read_bytes()
                                    for file in (path / 'model').iterdir() if file.is_file()}
            self.engines[pair] = (
                ctranslate2.Translator(pair if options else str(path / "model"), device="cpu", compute_type="int8",
                                      inter_threads=1, intra_threads=2, **options),
                sentencepiece.SentencePieceProcessor(model_proto=(path / "sentencepiece.model").read_bytes()))
        return self.engines[pair]

    def traditional(self, text):
        from opencc import OpenCC
        with self.lock:
            if not hasattr(self, '_traditional'):
                self._traditional = OpenCC('s2tw')
            return self._traditional.convert(text)

    def _infer(self, values, pair):
        engine, tokenizer = self._engine(pair)
        encoded = [tokenizer.encode(value, out_type=str) for value in values]
        output = engine.translate_batch(encoded, beam_size=2, max_decoding_length=512,
                                        repetition_penalty=1.05)
        return [tokenizer.decode(item.hypotheses[0]).replace("▁", " ").strip() for item in output]

    def _text(self, source, locale, kind):
        if kind == "name":
            from pypinyin import lazy_pinyin
            names = re.split(r"[、；;，,]+", source)
            if len(names) > 1:
                return ", ".join(self._text(name.strip(), locale, "name") for name in names if name.strip())
            if "/" in source:
                name, title = source.split("/", 1)
                return self._text(name.strip(), locale, "name") + " / " + self._text(title.strip(), locale, "text")
            if re.fullmatch(r"[\u3400-\u9fff]{2,5}", source):
                words = lazy_pinyin(source)
                surname = 2 if source[:2] in {"欧阳", "司马", "上官", "诸葛", "东方", "夏侯", "皇甫", "尉迟", "公孙", "慕容", "司徒", "司空"} else 1
                return "".join(words[:surname]).capitalize() + " " + "".join(words[surname:]).capitalize()
            return " ".join(word.capitalize()
                            for word in lazy_pinyin(source, errors=lambda value: [value]))
        if kind == "schedule":
            days = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"] if locale == "en" else ["lun.", "mar.", "mer.", "jeu.", "ven.", "sam.", "dim."]
            def schedule(match):
                day, periods, weeks, parity = match.groups()
                index = "一二三四五六日".find("日" if day == "天" else day)
                parts = [days[index], ("periods " if locale == "en" else "cours ") + periods,
                         ("weeks " if locale == "en" else "semaines ") + weeks]
                if parity:
                    parts.append(({"单": "odd", "双": "even"} if locale == "en" else
                                  {"单": "impaires", "双": "paires"})[parity])
                return " · ".join(parts)
            source = re.sub(r"星期([一二三四五六日天])第([\d,-]+)节\{([\d,-]+)周(?:[（(]([单双])[）)])?\}", schedule, source)
        # Preserve course identifiers exactly; translate only surrounding prose.
        pieces = CODE.split(source)
        selected = [i for i, value in enumerate(pieces) if HAN.search(value)]
        chunks, indices = [], []
        for i in selected:
            # Bound token lengths without dropping long course notes.
            for start in range(0, len(pieces[i]), 200):
                chunks.append(pieces[i][start:start + 200])
                indices.append(i)
        if chunks:
            translated = self._infer(chunks, "zh_en")
            if locale == "fr":
                translated = self._infer(translated, "en_fr")
            replacements = {}
            for index, value in zip(indices, translated):
                if not value.strip():
                    raise RuntimeError("Offline translation returned empty text")
                replacements.setdefault(index, []).append(value)
            for index, values in replacements.items():
                pieces[index] = " ".join(values)
        output = ""
        for piece in pieces:
            if output and piece and output[-1].isascii() and output[-1].isalnum() and piece[0].isascii() and piece[0].isalnum():
                output += " "
            output += piece
        return output.translate(str.maketrans({"（": "(", "）": ")"}))

    def translate(self, values, locale):
        if locale not in {"en", "fr"} or not isinstance(values, list) or not 1 <= len(values) <= 32:
            raise ValueError("Invalid translation batch")
        if any(not isinstance(item, dict) or set(item) - {"text", "kind"} or
               not isinstance(item.get("text"), str) or not 0 < len(item["text"]) <= 4000 or
               item.get("kind", "text") not in {"text", "name", "schedule"} for item in values):
            raise ValueError("Invalid translation item")
        if sum(len(item["text"]) for item in values) > 16000:
            raise ValueError("Translation batch too large")
        if not self.available:
            raise RuntimeError("Offline translation models are unavailable")
        results = []
        with self.lock:
            for item in values:
                source, kind = item["text"], item.get("kind", "text")
                key = (locale, source, kind)
                if key not in self.cache:
                    self.cache[key] = self._text(source, locale, kind) if HAN.search(source) else source
                    if len(self.cache) > 8192:
                        self.cache.popitem(last=False)
                else:
                    self.cache.move_to_end(key)
                results.append(self.cache[key])
        return results
