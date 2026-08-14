"""Official Google Ads country/language targeting with an AppData cache."""

import json
import logging
from pathlib import Path

from app_paths import get_app_data_dir


LOGGER = logging.getLogger(__name__)
TARGETING_CACHE_VERSION = 1
LEGACY_COUNTRIES = {"Egypt": "geoTargetConstants/2818"}
LEGACY_LANGUAGES = {
    "Arabic": "languageConstants/1019",
    "English": "languageConstants/1000",
}


class GoogleAdsTargetingService:
    def __init__(self, cache_path=None):
        self.cache_path = Path(cache_path or (get_app_data_dir() / "google_ads_targeting.json"))
        cached = self._read_cache()
        self.countries = cached.get("countries", {}).copy() or LEGACY_COUNTRIES.copy()
        self.languages = cached.get("languages", {}).copy() or LEGACY_LANGUAGES.copy()

    def _read_cache(self):
        try:
            data = json.loads(self.cache_path.read_text(encoding="utf-8"))
            if data.get("version") == TARGETING_CACHE_VERSION:
                return data
        except (OSError, ValueError, TypeError):
            pass
        return {}

    def _write_cache(self):
        self.cache_path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.cache_path.with_suffix(".tmp")
        temporary.write_text(json.dumps({
            "version": TARGETING_CACHE_VERSION,
            "countries": self.countries,
            "languages": self.languages,
        }, ensure_ascii=False, indent=2), encoding="utf-8")
        temporary.replace(self.cache_path)

    def refresh(self, ads_client, customer_id):
        """Load selectable targets from official Google Ads resources."""
        service = ads_client.get_service("GoogleAdsService")
        country_rows = service.search(
            customer_id=customer_id,
            query=("SELECT geo_target_constant.resource_name, geo_target_constant.name "
                   "FROM geo_target_constant "
                   "WHERE geo_target_constant.target_type = 'Country' "
                   "AND geo_target_constant.status = 'ENABLED'"),
        )
        language_rows = service.search(
            customer_id=customer_id,
            query=("SELECT language_constant.resource_name, language_constant.name "
                   "FROM language_constant WHERE language_constant.targetable = TRUE"),
        )
        countries = {
            row.geo_target_constant.name: row.geo_target_constant.resource_name
            for row in country_rows if row.geo_target_constant.name
        }
        languages = {
            row.language_constant.name: row.language_constant.resource_name
            for row in language_rows if row.language_constant.name
        }
        if not countries or not languages:
            raise RuntimeError("Google Ads returned an empty targeting list.")
        self.countries = dict(sorted(countries.items(), key=lambda item: item[0].casefold()))
        self.languages = dict(sorted(languages.items(), key=lambda item: item[0].casefold()))
        self._write_cache()
        return self.countries, self.languages

    def resolve_country(self, value):
        return self._resolve(value, self.countries, LEGACY_COUNTRIES, "country")

    def resolve_language(self, value):
        return self._resolve(value, self.languages, LEGACY_LANGUAGES, "language")

    @staticmethod
    def _resolve(value, current, legacy, kind):
        text = str(value or "")
        if text in current:
            return current[text]
        if text in current.values():
            return text
        if text in legacy:
            return legacy[text]
        folded = text.casefold()
        matches = [resource for name, resource in current.items() if name.casefold() == folded]
        if len(matches) == 1:
            return matches[0]
        raise ValueError(f"Unknown Google Ads {kind}: {text}")


TARGETING = GoogleAdsTargetingService()
